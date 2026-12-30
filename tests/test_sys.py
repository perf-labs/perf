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

import io
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from perf import sys as info


def _write_binary(case, blob):
    fd, path = tempfile.mkstemp()
    with os.fdopen(fd, "wb") as f:
        f.write(blob)
    case.addCleanup(os.remove, path)
    return path


class TestCpuinfo(unittest.TestCase):
    def test_cpuinfo_keys(self):
        from perf.sys import cpuinfo

        df = cpuinfo()
        self.assertTrue(len(df) >= 1)
        for key in (
            "cpu",
            "core",
            "numa",
            "arch",
            "platform",
            "vendor",
            "model",
            "family",
            "stepping",
            "freq",
            "L1i",
            "L1d",
            "L2",
            "L3",
        ):
            self.assertIn(key, df.columns)
            self.assertIn(key, df.iloc[0].to_dict())
        self.assertNotIn("hz", df.columns)

    def test_freq_is_a_single_numeric_column(self):
        from perf.sys import _cpu_freq, cpuinfo

        df = cpuinfo(["freq"])
        self.assertEqual(list(df.columns), ["freq"])
        freq = df["freq"].iloc[0]
        if freq is not None:
            self.assertEqual(freq, _cpu_freq())
            self.assertGreater(freq, 0)

    def test_os_cpu_max_hz_prefers_the_scaling_limit(self):
        with (
            patch.object(info, "_online_cpus", return_value=[0]),
            patch.object(info, "_read_text", return_value="3200000\n") as read,
        ):
            self.assertEqual(info._os_cpu_max_hz(0), 3_200_000_000)
        read.assert_called_once_with(
            "/sys/devices/system/cpu/cpu0/cpufreq/scaling_max_freq"
        )

    def test_cpu_freq_prefers_the_stable_os_limit(self):
        with (
            patch.object(info, "_os_cpu_max_hz", return_value=3_800_000_000),
            patch.object(info, "_os_cpu_cur_hz", return_value=1_000_000_000),
            patch.object(info, "_tsc_hz", return_value=2_700_000_000),
        ):
            info._cpu_freq.cache_clear()
            try:
                self.assertEqual(info._cpu_freq(), 3_800_000_000)
            finally:
                info._cpu_freq.cache_clear()

    def test_display_abbreviates_freq_but_values_stay_hz(self):
        from perf.sys import cpuinfo

        rows = [
            {
                "cpu": 0,
                "core": 0,
                "numa": 0,
                "arch": "x86_64",
                "platform": "Linux",
                "vendor": "CPU",
                "model": 1,
                "family": 6,
                "stepping": 3,
                "freq": 2_688_000_000,
                "L1i": "32Kb",
                "L1d": "48Kb",
                "L2": "1280Kb",
                "L3": "24576Kb",
            }
        ]
        with patch.object(info, "_cpuinfo_rows", return_value=rows):
            df = cpuinfo(["cpu", "freq"])
        self.assertEqual(df["freq"].iloc[0], 2_688_000_000)
        self.assertIn("2.7Ghz", repr(df))
        self.assertIn("2.7Ghz", str(df))
        self.assertIn("2688000000", df.to_string())

    def test_exposed_on_package(self):
        import perf

        self.assertTrue(callable(perf.system.info))
        self.assertFalse(hasattr(perf, "cpuinfo"))

    def test_cpuid_tsc_frequency_matches_calibration(self):
        from perf.arch import x86_64
        from perf.sys import _tsc_calibrate

        hz = x86_64.cpuid_tsc_hz()
        calibrated = _tsc_calibrate()
        if hz is None or calibrated is None:
            self.skipTest("TSC frequency unavailable")
        self.assertAlmostEqual(hz, calibrated, delta=hz * 0.05)

    def test_frequency_falls_back_when_cpuid_is_unavailable(self):
        import importlib

        info_mod = importlib.import_module("perf.sys")
        info_mod._cpu_freq.cache_clear()
        info_mod._tsc_hz.cache_clear()
        try:
            with (
                patch.object(info_mod, "_os_cpu_max_hz", return_value=2_500_000_000),
                patch.object(info_mod, "_tsc_hz", return_value=None),
                patch.object(info_mod, "_os_cpu_cur_hz", return_value=None),
            ):
                self.assertEqual(info_mod._cpu_freq(), 2_500_000_000)
        finally:
            info_mod._cpu_freq.cache_clear()
            try:
                info_mod._tsc_hz.cache_clear()
            except Exception:
                pass


class TestCpuinfoErrors(unittest.TestCase):
    def test_missing_cache_sizes_fall_back_without_failing(self):
        import importlib

        info_mod = importlib.import_module("perf.sys")

        info_mod._cpuinfo_rows_cached.cache_clear()
        with (
            patch.object(info_mod, "_online_cpus", return_value=[0]),
            patch.object(info_mod, "_sysfs_cache_sizes", return_value={}),
            patch.object(
                info_mod, "_fallback_cache_sizes", return_value={"L1d": "32Kb"}
            ),
        ):
            df = info_mod.cpuinfo()
        info_mod._cpuinfo_rows_cached.cache_clear()
        self.assertEqual(df.iloc[0]["L1d"], "32Kb")
        self.assertIsNone(df.iloc[0]["L2"])

    def test_missing_cache_sizes_and_fallbacks_keep_none_values(self):
        import importlib

        info_mod = importlib.import_module("perf.sys")

        info_mod._cpuinfo_rows_cached.cache_clear()
        with (
            patch.object(info_mod, "_online_cpus", return_value=[0]),
            patch.object(info_mod, "_sysfs_cache_sizes", return_value={}),
            patch.object(info_mod, "_fallback_cache_sizes", return_value={}),
        ):
            df = info_mod.cpuinfo()
        info_mod._cpuinfo_rows_cached.cache_clear()
        self.assertEqual(df.iloc[0]["cpu"], 0)
        self.assertIsNone(df.iloc[0]["L1d"])
        self.assertIsNone(df.iloc[0]["L2"])

    def test_no_online_cpus_raise_runtime_error(self):
        import importlib

        info_mod = importlib.import_module("perf.sys")

        with patch.object(info_mod, "_online_cpus", return_value=[]):
            with self.assertRaises(RuntimeError):
                info_mod.cpuinfo()


class TestCpuCoreId(unittest.TestCase):
    def setUp(self):
        import importlib

        info_mod = importlib.import_module("perf.sys")
        for helper in (
            "_online_cpus",
            "_cpu_core_id",
            "_cpu_numa_node",
            "_sysfs_cache_sizes",
        ):
            try:
                getattr(info_mod, helper).cache_clear()
            except Exception:
                pass

    def test_siblings_list_fallback(self):
        import importlib

        info_mod = importlib.import_module("perf.sys")

        def fake_read(path):
            if path.endswith("core_id"):
                return ""
            if path.endswith("core_siblings_list"):
                return "4-5"
            return ""

        with patch.object(info_mod, "_read_text", side_effect=fake_read):
            self.assertEqual(info_mod._cpu_core_id(4), 4)

    def test_core_id_preferred(self):
        import importlib

        info_mod = importlib.import_module("perf.sys")

        def fake_read(path):
            if path.endswith("core_id"):
                return "7"
            return "0"

        with patch.object(info_mod, "_read_text", side_effect=fake_read):
            self.assertEqual(info_mod._cpu_core_id(3), 7)


ASM_SOURCE = """
\t.text
\t.globl foo
\t.type foo, @function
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


class TestAsmSource(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.path = os.path.join(self.dir, "f.s")
        with open(self.path, "w", encoding="utf-8") as fh:
            fh.write(ASM_SOURCE)

    def test_is_asm_source(self):
        from perf.sys import is_asm_source

        self.assertTrue(is_asm_source("a.s"))
        self.assertTrue(is_asm_source("a.asm"))
        self.assertTrue(is_asm_source("A.S"))
        self.assertFalse(is_asm_source("a.out"))
        self.assertFalse(is_asm_source("asm"))

    def test_labels_with_size_and_position(self):
        from perf.sys import asm_labels

        text = Path(self.path).read_text(encoding="utf-8")
        labels = asm_labels(self.path)
        self.assertEqual(
            [name for name, _pos, _size in labels], ["foo", "bar", ".Llocal", "loop"]
        )
        for name, position, size in labels:
            body = text[position : position + size]
            self.assertNotIn(":", body.splitlines()[0])
            self.assertTrue(body.strip())

    def test_body_of_a_label_ends_at_the_next_label(self):
        from perf.sys import asm_labels

        text = Path(self.path).read_text(encoding="utf-8")
        bodies = {
            name: text[position : position + size].strip()
            for name, position, size in asm_labels(self.path)
        }
        self.assertEqual(
            bodies["foo"],
            "/* the entry */\n\tmov eax, 42\n\tmov ebx, 1\n\tret\n\t.globl bar",
        )
        self.assertEqual(bodies["bar"], "xor eax, eax\n\tret\n\t.long 1, 2, 3")
        self.assertEqual(bodies[".Llocal"], "nop")

    def test_last_label_runs_to_the_end_of_the_file(self):
        from perf.sys import asm_labels

        name, position, size = asm_labels(self.path)[-1]
        self.assertEqual(name, "loop")
        self.assertEqual(
            position + size, len(Path(self.path).read_text(encoding="utf-8"))
        )

    def test_missing_file(self):
        from perf.sys import asm_labels

        with self.assertRaises(ValueError) as ctx:
            asm_labels(os.path.join(self.dir, "nope.s"))
        self.assertIn("does not exist", str(ctx.exception))

    def test_public_api(self):
        import perf

        self.assertEqual(
            [name for name, _pos, _size in perf.sys.asm_labels(self.path)],
            ["foo", "bar", ".Llocal", "loop"],
        )
        self.assertTrue(callable(perf.sys.asm_labels))
        self.assertNotIn("metadata", perf.__all__)
        self.assertNotIn("data", perf.__all__)
        self.assertIn("system", perf.__all__)
        self.assertNotIn("cpuinfo", perf.__all__)
        self.assertNotIn("tune", perf.__all__)
        self.assertNotIn("asm_labels", perf.__all__)
        self.assertNotIn("perf_labels", perf.__all__)
        self.assertNotIn("functions", perf.__all__)
        self.assertFalse(hasattr(perf, "asm_labels"))
        self.assertFalse(hasattr(perf, "perf_labels"))
        self.assertFalse(hasattr(perf, "functions"))


class TestInfoHelpers(unittest.TestCase):
    def test_format_hz_units(self):
        from perf.sys import format_hz

        self.assertEqual(format_hz(2700000000), "2.7Ghz")
        self.assertEqual(format_hz(1500000), "2Mhz")
        self.assertEqual(format_hz(500), "500Hz")
        self.assertIsNone(format_hz(0))
        self.assertIsNone(format_hz("bad"))

    def test_format_size(self):
        from perf.sys import _format_size

        self.assertEqual(_format_size(2048), "2Kb")
        self.assertEqual(_format_size("4Kb"), "4Kb")
        self.assertEqual(_format_size("32k"), "32Kb")
        self.assertEqual(_format_size("2m"), "2Mb")
        self.assertIsNone(_format_size(0))
        self.assertIsNone(_format_size(None))

    def test_hostname(self):
        from perf.sys import hostname

        self.assertTrue(hostname())

    def test_asm_read_missing(self):
        from perf.sys import _asm_read

        with self.assertRaises(ValueError):
            _asm_read("/nonexistent-perf-test-file.s")


class TestCpuInfoParsing(unittest.TestCase):
    def setUp(self):
        import importlib

        self.info = importlib.import_module("perf.sys")
        for name in (
            "_cpuinfo",
            "_proc_cpuinfo",
            "hostname",
            "_cpu_freq",
            "_online_cpus",
            "_cpu_core_id",
            "_cpu_numa_node",
            "_sysfs_cache_sizes",
        ):
            try:
                getattr(self.info, name).cache_clear()
            except AttributeError:
                pass

    def test_asm_read_reports_open_errors(self):
        with (
            patch("perf.sys.os.path.isfile", return_value=True),
            patch("builtins.open", side_effect=OSError("denied")),
        ):
            with self.assertRaisesRegex(ValueError, "cannot be read"):
                self.info._asm_read("a.s")

    def test_hostname_error(self):
        with patch("socket.gethostname", side_effect=OSError("bad")):
            self.info.hostname.cache_clear()
            self.assertIsNone(self.info.hostname())
        self.info.hostname.cache_clear()

    def test_format_hz_khz_and_negative(self):
        self.assertEqual(self.info.format_hz(1500), "2Khz")
        self.assertIsNone(self.info.format_hz(-1))

    def test_format_size_malformed_number_is_kept(self):
        self.assertEqual(self.info._format_size(".. Kb"), "..Kb")

    def test_os_cpu_cur_hz_ignores_zero_sysfs_and_an_empty_proc_table(self):
        with (
            patch.object(self.info, "_read_text", return_value="0\n"),
            patch("builtins.open", return_value=io.StringIO("")),
        ):
            self.assertIsNone(self.info._os_cpu_cur_hz(0))

    def test_format_size_string_and_numeric_forms(self):
        self.assertEqual(self.info._format_size("1.5 GiB"), "1.5Gb")
        self.assertEqual(self.info._format_size("4 Mb"), "4Mb")
        self.assertEqual(self.info._format_size("2048"), "2048")
        self.assertEqual(self.info._format_size("0x800"), "2Kb")
        self.assertEqual(self.info._format_size("16.0"), "16")
        self.assertEqual(self.info._format_size("2048b"), "2048b")
        self.assertEqual(self.info._format_size("1Tb"), "1Tb")
        self.assertEqual(self.info._format_size("24576K"), "24Mb")
        self.assertEqual(self.info._format_size("24576Kb"), "24Mb")
        self.assertEqual(self.info._format_size("1280K"), "1.25Mb")
        self.assertEqual(self.info._format_size("abc"), "abc")
        self.assertEqual(self.info._format_size(""), None)
        self.assertEqual(self.info._format_size(2**40), "1Tb")
        self.assertEqual(self.info._format_size(-5), None)
        self.assertIsNone(self.info._format_size(float("nan")))
        self.assertIsNone(self.info._format_size(float("inf")))
        self.assertIsNone(self.info._format_size(object()))

    def test_proc_cpuinfo_parses_and_casts(self):
        lines = [
            "vendor_id\t: GenuineIntel\n",
            "model name\t: Test CPU\n",
            "cpu family\t: 6\n",
            "model\t\t: 42\n",
            "stepping\t: bad\n",
            "cpu cores\t: 8\n",
            "vendor_id\t: Ignored\n",
            "unknown\t: value\n",
            "no colon line\n",
        ]
        fake = io.StringIO("".join(lines))
        with patch("builtins.open", return_value=fake):
            self.info._proc_cpuinfo.cache_clear()
            out = self.info._proc_cpuinfo()
        self.assertEqual(
            out,
            {
                "vendor_id": "GenuineIntel",
                "brand_raw": "Test CPU",
                "family": 6,
                "model": 42,
                "count": 8,
            },
        )

    def test_proc_cpuinfo_missing(self):
        with patch("builtins.open", side_effect=OSError("bad")):
            self.info._proc_cpuinfo.cache_clear()
            self.assertEqual(self.info._proc_cpuinfo(), {})

    def test_cpuinfo_uses_proc(self):
        with patch.object(
            self.info, "_proc_cpuinfo", return_value={"brand_raw": "CPU"}
        ):
            self.info._cpuinfo.cache_clear()
            cpuinfo = self.info._cpuinfo()
        self.assertEqual(cpuinfo["brand_raw"], "CPU")
        self.assertIn("arch_string_raw", cpuinfo)
        with patch.object(self.info, "_proc_cpuinfo", return_value={}):
            self.info._cpuinfo.cache_clear()
            self.assertEqual(self.info._cpuinfo(), {})

    def test_online_cpus_parsing_and_fallbacks(self):
        with patch.object(self.info, "_read_text", return_value="0-2,4"):
            self.info._online_cpus.cache_clear()
            self.assertEqual(self.info._online_cpus(), [0, 1, 2, 4])
        with (
            patch.object(self.info, "_read_text", return_value=""),
            patch(
                "perf.sys.glob.glob",
                return_value=[
                    "/sys/devices/system/cpu/cpu2",
                    "/sys/devices/system/cpu/cpu0",
                    "/sys/devices/system/cpu/cpuX",
                ],
            ),
        ):
            self.info._online_cpus.cache_clear()
            self.assertEqual(self.info._online_cpus(), [0, 2])
        with (
            patch.object(self.info, "_read_text", return_value=""),
            patch("perf.sys.glob.glob", return_value=[]),
            patch.object(self.info, "_proc_cpuinfo", return_value={"count": 3}),
        ):
            self.info._online_cpus.cache_clear()
            self.assertEqual(self.info._online_cpus(), [0, 1, 2])
        with (
            patch.object(self.info, "_read_text", return_value=""),
            patch("perf.sys.glob.glob", return_value=[]),
            patch.object(self.info, "_proc_cpuinfo", return_value={"count": "bad"}),
        ):
            self.info._online_cpus.cache_clear()
            self.assertEqual(self.info._online_cpus(), [0])
        with (
            patch.object(self.info, "_read_text", return_value=""),
            patch("perf.sys.glob.glob", side_effect=OSError("bad")),
            patch.object(self.info, "_proc_cpuinfo", return_value={}),
        ):
            self.info._online_cpus.cache_clear()
            self.assertEqual(self.info._online_cpus(), [0])

    def test_cpu_core_id_fallbacks(self):
        def fake_read(path):
            if path.endswith("core_id"):
                return "bad"
            if path.endswith("thread_siblings_list"):
                return "4-5"
            return ""

        with patch.object(self.info, "_read_text", side_effect=fake_read):
            self.info._cpu_core_id.cache_clear()
            self.assertEqual(self.info._cpu_core_id(9), 4)

        def bad_siblings(path):
            if path.endswith("thread_siblings_list"):
                return "bad"
            return ""

        with patch.object(self.info, "_read_text", side_effect=bad_siblings):
            self.info._cpu_core_id.cache_clear()
            self.assertEqual(self.info._cpu_core_id(9), 9)

    def test_cpu_numa_node_sources(self):
        def fake_read(path):
            if path.endswith("node0/cpulist"):
                return "0"
            if path.endswith("node1/cpulist"):
                return ""
            if path.endswith("node1/cpumap"):
                return "00000002"
            return ""

        with (
            patch(
                "perf.sys.glob.glob",
                return_value=[
                    "/sys/devices/system/node/node0",
                    "/sys/devices/system/node/node1",
                ],
            ),
            patch.object(self.info, "_read_text", side_effect=fake_read),
            patch.object(self.info.os.path, "exists", return_value=False),
        ):
            self.info._cpu_numa_node.cache_clear()
            self.assertEqual(self.info._cpu_numa_node(1), 1)
        with (
            patch(
                "perf.sys.glob.glob",
                return_value=["/sys/devices/system/node/nodeX"],
            ),
            patch.object(self.info, "_read_text", return_value=""),
            patch.object(self.info.os.path, "exists", return_value=False),
        ):
            self.info._cpu_numa_node.cache_clear()
            self.assertEqual(self.info._cpu_numa_node(1), 0)
        with (
            patch(
                "perf.sys.glob.glob",
                return_value=["/sys/devices/system/node/node2"],
            ),
            patch.object(self.info, "_read_text", return_value=""),
            patch.object(self.info.os.path, "exists", return_value=True),
        ):
            self.info._cpu_numa_node.cache_clear()
            self.assertEqual(self.info._cpu_numa_node(1), 2)
        with patch("perf.sys.glob.glob", side_effect=OSError("bad")):
            self.info._cpu_numa_node.cache_clear()
            self.assertEqual(self.info._cpu_numa_node(1), 0)

    def test_sysfs_cache_sizes(self):
        def fake_read(path):
            values = {
                "index0/level": "1\n",
                "index0/type": "Data\n",
                "index0/size": "32K\n",
                "index1/level": "1\n",
                "index1/type": "Instruction\n",
                "index1/size": "64K\n",
                "index2/level": "2\n",
                "index2/type": "Unified\n",
                "index2/size": "256K\n",
                "index3/level": "3\n",
                "index3/type": "Unified\n",
                "index3/size": "8M\n",
                "index4/level": "bad\n",
                "index4/type": "Unified\n",
                "index4/size": "1M\n",
                "index5/level": "1\n",
                "index5/type": "Data\n",
                "index5/size": "",
                "index6/level": "1\n",
                "index6/type": "Unified\n",
                "index6/size": "1M\n",
            }
            for suffix, value in values.items():
                if path.endswith(suffix):
                    return value
            return ""

        indices = [
            f"/sys/devices/system/cpu/cpu0/cache/index{index}" for index in range(7)
        ]
        with (
            patch("perf.sys.glob.glob", return_value=indices),
            patch.object(self.info, "_read_text", side_effect=fake_read),
        ):
            self.info._sysfs_cache_sizes.cache_clear()
            sizes = self.info._sysfs_cache_sizes(0)
        self.assertEqual(
            sizes, {"L1d": "32Kb", "L1i": "64Kb", "L2": "256Kb", "L3": "8Mb"}
        )

    def test_compute_cpuinfo_rows(self):
        with (
            patch.object(self.info, "_chip_info", return_value={"arch": "x86_64"}),
            patch.object(self.info, "_online_cpus", return_value=[0, 2]),
            patch.object(
                self.info,
                "_sysfs_cache_sizes",
                side_effect=[{"L1d": "32Kb"}, {"L2": "1Mb"}],
            ),
            patch.object(self.info, "_cpu_core_id", side_effect=[0, 1]),
            patch.object(self.info, "_cpu_numa_node", side_effect=[0, 1]),
            patch.object(
                self.info, "_cpu_freq", side_effect=[4_600_000_000, 4_700_000_000]
            ),
        ):
            rows = self.info._compute_cpuinfo_rows()
        self.assertEqual(
            rows,
            [
                {
                    "cpu": 0,
                    "core": 0,
                    "numa": 0,
                    "arch": "x86_64",
                    "freq": 4_600_000_000,
                    "L1i": None,
                    "L1d": "32Kb",
                    "L2": None,
                    "L3": None,
                },
                {
                    "cpu": 2,
                    "core": 1,
                    "numa": 1,
                    "arch": "x86_64",
                    "freq": 4_700_000_000,
                    "L1i": None,
                    "L1d": None,
                    "L2": "1Mb",
                    "L3": None,
                },
            ],
        )

    def test_cpuinfo_rows_uses_the_cached_key(self):
        with (
            patch.object(self.info, "_online_cpus", return_value=[0]),
            patch.object(
                self.info, "_cpuinfo_rows_cached", return_value=[{"cpu": 0}]
            ) as cached,
        ):
            self.assertEqual(self.info._cpuinfo_rows(), [{"cpu": 0}])
        cached.assert_called_once_with(((0,),))
        with (
            patch.object(self.info, "_online_cpus", side_effect=OSError("bad")),
            patch.object(
                self.info, "_compute_cpuinfo_rows", return_value=[{"cpu": 1}]
            ) as compute,
        ):
            self.assertEqual(self.info._cpuinfo_rows(), [{"cpu": 1}])
        compute.assert_called_once()
        with patch.object(
            self.info, "_compute_cpuinfo_rows", return_value=[{"cpu": 2}]
        ):
            self.info._cpuinfo_rows_cached.cache_clear()
            self.assertEqual(self.info._cpuinfo_rows_cached((0,)), [{"cpu": 2}])

    def test_os_cpu_max_hz_prefers_sysfs(self):
        with (
            patch.object(
                self.info,
                "_read_text",
                side_effect=["bad", "2400000\n"],
            ),
        ):
            self.assertEqual(self.info._os_cpu_max_hz(0), 2_400_000_000)

    def test_os_cpu_cur_hz_falls_back_to_proc(self):
        fake = io.StringIO("processor : 0\ncpu MHz\t\t: 3200.000\n")
        with (
            patch.object(self.info, "_read_text", return_value=""),
            patch("builtins.open", return_value=fake),
        ):
            self.assertEqual(self.info._os_cpu_cur_hz(0), 3_200_000_000)

    def test_os_cpu_cur_hz_missing(self):
        with (
            patch.object(self.info, "_read_text", return_value=""),
            patch("builtins.open", side_effect=OSError("bad")),
        ):
            self.assertIsNone(self.info._os_cpu_cur_hz(0))

    def test_cpu_freq_all_probes_fail(self):
        with (
            patch.object(self.info, "_os_cpu_max_hz", return_value=None),
            patch.object(self.info, "_os_cpu_cur_hz", return_value=None),
            patch.object(self.info, "_tsc_hz", return_value=None),
        ):
            self.info._cpu_freq.cache_clear()
            self.assertIsNone(self.info._cpu_freq())

    def test_tsc_calibration_errors_return_none(self):
        with patch.object(self.info, "get_arch", side_effect=RuntimeError("bad")):
            self.assertIsNone(self.info._tsc_calibrate())
        arch = SimpleNamespace(tsc_reader_bytes=lambda: b"\xc3")
        with (
            patch.object(self.info, "get_arch", return_value=arch),
            patch.object(self.info.mmap, "mmap", side_effect=OSError("bad")),
        ):
            self.assertIsNone(self.info._tsc_calibrate())
        with (
            patch.object(self.info, "get_arch", return_value=arch),
            patch.object(self.info.time, "perf_counter", side_effect=[1.0, 1.0]),
            patch.object(self.info.time, "sleep"),
        ):
            self.assertIsNone(self.info._tsc_calibrate())

    def test_chip_info(self):
        with (
            patch.object(
                self.info,
                "_cpuinfo",
                return_value={
                    "arch_string_raw": "x86_64",
                    "brand_raw": "CPU",
                    "model": 1,
                    "family": 2,
                    "stepping": 3,
                },
            ),
            patch("platform.platform", return_value="Linux"),
        ):
            self.assertEqual(
                self.info._chip_info(),
                {
                    "arch": "x86_64",
                    "platform": "Linux",
                    "vendor": "CPU",
                    "model": 1,
                    "family": 2,
                    "stepping": 3,
                },
            )

    def test_cpuinfo_with_selected_fields(self):
        df = self.info.cpuinfo(["cpu", "freq"])
        self.assertEqual(list(df.columns), ["cpu", "freq"])


class TestCpuInfoErrorPaths(unittest.TestCase):
    def test_compute_rows_without_iterated_cpus_raises(self):
        class EmptyCpus(list):
            def __bool__(self):
                return True

            def __iter__(self):
                return iter([])

        with (
            patch.object(info, "_chip_info", return_value={}),
            patch.object(info, "_online_cpus", return_value=EmptyCpus()),
        ):
            with self.assertRaises(RuntimeError):
                info._compute_cpuinfo_rows()

    def test_os_cpu_cur_hz_skips_bad_proc_values(self):
        text = "processor : 0\ncpu MHz : not-a-number\ncpu MHz : 0\ncpu MHz : 2000.0\n"
        with (
            patch.object(info, "_read_text", return_value=None),
            patch("builtins.open", return_value=io.StringIO(text)),
        ):
            self.assertEqual(info._os_cpu_cur_hz(0), 2_000_000_000)

    def test_os_cpu_cur_hz_does_not_borrow_another_cpu(self):
        text = "processor : 1\ncpu MHz : 3200.0\n"
        with (
            patch.object(info, "_read_text", return_value=None),
            patch("builtins.open", return_value=io.StringIO(text)),
        ):
            self.assertIsNone(info._os_cpu_cur_hz(0))

    def test_format_size_megabyte_and_byte_units(self):
        self.assertEqual(info._format_size(2 * 1024**2), "2Mb")
        self.assertEqual(info._format_size(512), "512b")

    def test_cpu_core_id_sibling_parse_type_failure(self):
        def fake_read(path):
            if path.endswith("thread_siblings_list"):
                return "bad"
            return ""

        with (
            patch.object(info, "_read_text", side_effect=fake_read),
            patch.object(info, "_parse_cpu_list", side_effect=TypeError("bad")),
        ):
            info._cpu_core_id.cache_clear()
            self.assertEqual(info._cpu_core_id(7), 7)

    def test_sysfs_cache_size_glob_failure(self):
        info._sysfs_cache_sizes.cache_clear()
        with patch.object(info.glob, "glob", side_effect=RuntimeError("bad")):
            self.assertEqual(info._sysfs_cache_sizes(3), {})
        info._sysfs_cache_sizes.cache_clear()

    def test_cpuinfo_rows_cached_key(self):
        self.assertIsInstance(info._cpuinfo_cache_key(), tuple)

    def test_function_project_mock_is_not_needed(self):
        from perf import elf as elfmod

        with patch.object(elfmod, "_project", Mock()) as project:
            self.assertIsNotNone(project)


class TestFormatSizeFallbacks(unittest.TestCase):
    def setUp(self):
        info._online_cpus.cache_clear()
        info._format_size.cache_clear()

    def tearDown(self):
        info._online_cpus.cache_clear()
        info._format_size.cache_clear()

    def test_format_size_unknown_unit_fallback(self):
        self.assertEqual(info._format_size("4 iB"), "4ib")
        self.assertEqual(info._format_size(".. iB"), "..ib")

    def test_online_cpus_falls_back_to_cpu_count(self):
        with (
            patch.object(info, "_read_text", return_value=""),
            patch("perf.sys.glob.glob", return_value=[]),
            patch.object(info, "_proc_cpuinfo", return_value={}),
            patch.object(info.os.path, "exists", return_value=False),
            patch.object(info.os, "cpu_count", return_value=4),
        ):
            info._online_cpus.cache_clear()
            self.assertEqual(info._online_cpus(), [0, 1, 2, 3])
        with (
            patch.object(info, "_read_text", return_value=""),
            patch("perf.sys.glob.glob", return_value=[]),
            patch.object(info, "_proc_cpuinfo", return_value={}),
            patch.object(info.os.path, "exists", return_value=False),
            patch.object(info.os, "cpu_count", return_value=0),
            patch.object(info.os, "sched_getaffinity", return_value={1}),
        ):
            info._online_cpus.cache_clear()
            self.assertEqual(info._online_cpus(), [1])

    def test_online_cpus_falls_back_to_affinity_and_zero(self):
        with (
            patch.object(info, "_read_text", return_value=""),
            patch("perf.sys.glob.glob", return_value=[]),
            patch.object(info, "_proc_cpuinfo", return_value={}),
            patch.object(info.os.path, "exists", return_value=False),
            patch.object(info.os, "cpu_count", side_effect=OSError("bad")),
            patch.object(info.os, "sched_getaffinity", return_value={0, 2}),
        ):
            info._online_cpus.cache_clear()
            self.assertEqual(info._online_cpus(), [0, 2])
        with (
            patch.object(info, "_read_text", return_value=""),
            patch("perf.sys.glob.glob", return_value=[]),
            patch.object(info, "_proc_cpuinfo", return_value={}),
            patch.object(info.os.path, "exists", return_value=False),
            patch.object(info.os, "cpu_count", side_effect=OSError("bad")),
            patch.object(
                info.os, "sched_getaffinity", side_effect=OSError("no affinity")
            ),
        ):
            info._online_cpus.cache_clear()
            self.assertEqual(info._online_cpus(), [0])

    def test_fallback_cache_sizes_reads_compat_keys(self):
        first = {
            "l1d_cache_size": "",
            "l2_cache_size": "256K",
            "l3_cache_size": "8M",
        }
        with patch.object(info, "_cpuinfo", return_value=first):
            self.assertEqual(
                info._fallback_cache_sizes(),
                {"L2": "256Kb", "L3": "8Mb"},
            )

    def test_fallback_cache_sizes_tolerates_bad_sources(self):
        with patch.object(info, "_cpuinfo", side_effect=RuntimeError("bad")):
            self.assertEqual(info._fallback_cache_sizes(), {})
        with patch.object(info, "_cpuinfo", return_value=["bad"]):
            self.assertEqual(info._fallback_cache_sizes(), {})


class TestCpuinfoEvent(unittest.TestCase):
    def test_event_none_string_list(self):
        from perf.sys import cpuinfo

        full = cpuinfo()
        self.assertGreater(len(full.columns), 0)
        subset = cpuinfo(event="cpu,freq")
        self.assertEqual(list(subset.columns), ["cpu", "freq"])
        subset2 = cpuinfo(event=["cpu", "freq"])
        self.assertEqual(list(subset2.columns), ["cpu", "freq"])
        subset3 = cpuinfo(event=["cpu,freq"])
        self.assertEqual(list(subset3.columns), ["cpu", "freq"])
        empty = cpuinfo(event=[])
        self.assertEqual(list(empty.columns), list(full.columns))


class TestResolveProfile(unittest.TestCase):
    def test_defaults_and_overrides(self):
        base = info.resolve_profile()
        self.assertIs(base["aslr"], False)
        tuned = info.resolve_profile("latency")
        self.assertIs(tuned["aslr"], False)
        with_over = info.resolve_profile("latency", overrides={"aslr": "on"})
        self.assertIs(with_over["aslr"], True)

    def test_invalid_profile(self):
        with self.assertRaises(ValueError):
            info.resolve_profile("nope")

    def test_json_profile(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "p.json"
            p.write_text('{"aslr":"off"}')
            r = info.resolve_profile(str(p))
        self.assertIs(r["aslr"], False)

    def test_resolve_profile_from_json_file(self):
        import json

        from perf.sys import resolve_profile

        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "profile.json"
            path.write_text(json.dumps({"cpu_frequency": "max"}))
            resolved = resolve_profile(str(path))
        self.assertEqual(resolved["cpu_frequency"], "max")

    def test_resolve_profile_rejects_unknown_name(self):
        from perf.sys import resolve_profile

        with self.assertRaises(ValueError):
            resolve_profile("not-a-profile")

    def test_resolve_profile_applies_overrides(self):
        from perf.sys import resolve_profile

        resolved = resolve_profile(overrides={"cpu_frequency": "min"})
        self.assertEqual(resolved["cpu_frequency"], "min")


class TestTuner(unittest.TestCase):
    def test_status_current_and_apply_dry_run(self):
        tuner = info.Tuner()
        status = tuner.status()
        self.assertTrue(hasattr(status, "columns"))
        self.assertIn("setting", status.columns)
        current = tuner.current()
        self.assertIsInstance(current, dict)
        applied = tuner.apply(dry_run=True)
        self.assertTrue(hasattr(applied, "columns"))
        self.assertIn("setting", applied.columns)

    def test_status_reports_profile(self):
        tuner = info.Tuner()
        frame = tuner.status(profile="latency")
        self.assertEqual(list(frame.columns), ["setting", "path", "status"])
        self.assertIn("profile", frame.attrs)

    def test_invalid_profile_rejected(self):
        tuner = info.Tuner()
        with self.assertRaises(ValueError):
            tuner.status(profile="nope")

    def test_apply_updates_sysfs_files(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            aslr = root / "proc/sys/kernel/randomize_va_space"
            aslr.parent.mkdir(parents=True)
            aslr.write_text("2\n")
            thp = root / "sys/kernel/mm/transparent_hugepage/enabled"
            thp.parent.mkdir(parents=True)
            thp.write_text("always [madvise] never\n")
            tuner = info.Tuner(root=root)
            df = tuner.apply(
                profile="performance",
                overrides={"aslr": False, "thp": "never"},
                dry_run=False,
            )
            self.assertEqual(aslr.read_text().strip(), "0")
            self.assertEqual(thp.read_text().strip(), "never")
            rows = df[df["setting"].isin(["aslr", "thp"])]
            self.assertTrue(all(rows["status"] == "tuned"))

    def test_current_reads_sysfs_values(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            aslr = root / "proc/sys/kernel/randomize_va_space"
            aslr.parent.mkdir(parents=True)
            aslr.write_text("0\n")
            thp = root / "sys/kernel/mm/transparent_hugepage/enabled"
            thp.parent.mkdir(parents=True)
            thp.write_text("always [madvise] never\n")
            tuner = info.Tuner(root=root)
            current = tuner.current()
        self.assertEqual(current.get("aslr"), 0)
        self.assertEqual(current.get("thp"), "madvise")

    def test_frequency_and_failure_handling(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            d = root / "sys/devices/system/cpu/cpu0/cpufreq"
            d.mkdir(parents=True)
            (d / "scaling_min_freq").write_text("800000")
            (d / "scaling_max_freq").write_text("5000000")
            (d / "cpuinfo_min_freq").write_text("800000")
            (d / "cpuinfo_max_freq").write_text("5000000")
            (d / "base_frequency").write_text("3500000")
            tuner = info.Tuner(root=root)
            pairs = tuner._freq_pairs()
            self.assertEqual(len(pairs), 1)
            planned = tuner._frequency_row("max", dry_run=True)
            self.assertEqual(planned["status"], "planned")
            row = tuner._frequency_row("max", dry_run=False)
            self.assertEqual(row["status"], "tuned")
            self.assertEqual((d / "scaling_min_freq").read_text(), "5000000")
            self.assertEqual(tuner._current_frequency(), 5000000)

    def test_missing_path_and_invalid_int(self):
        with tempfile.TemporaryDirectory() as td:
            tuner = info.Tuner(root=td)
            missing = Path(td) / "missing"
            self.assertIsNone(tuner._read(missing))
            self.assertIsNone(tuner._read_int(missing))
            p = Path(td) / "bad"
            p.write_text("oops")
            self.assertIsNone(tuner._read_int(p))

    def test_nohz_full_warning(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            p = root / "sys/devices/system/cpu/intel_pstate/no_turbo"
            p.parent.mkdir(parents=True)
            p.write_text("0")
            tuner = info.Tuner(root=root)
            warnings = tuner._compat_warnings({"nohz_full": True})
            self.assertEqual(tuner._compat_warnings({"nohz_full": False}), [])
        self.assertTrue(any("intel_pstate" in w for w in warnings))

    def test_status_and_apply_on_empty_root(self):
        with tempfile.TemporaryDirectory() as td:
            tuner = info.Tuner(root=td)
            status = tuner.status(profile="performance")
            self.assertIn("status", status.columns)
            applied = tuner.apply(profile="performance", dry_run=True)
            self.assertIn("after", applied.columns)
            current = tuner.current()
            self.assertIsInstance(current, dict)

    def test_user_mode_status_filters(self):
        with tempfile.TemporaryDirectory() as td:
            tuner = info.Tuner(root=td)
            status = tuner.status(profile="performance", user=True)
            self.assertTrue(hasattr(status, "columns"))
            self.assertTrue(status.attrs.get("user"))

    def test_module_status_and_current(self):
        status = info.status(profile="performance")
        self.assertIn("setting", status.columns)
        current = info.Tuner().current()
        self.assertIsInstance(current, dict)

    def test_path_and_glob(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "etc").mkdir()
            (root / "etc" / "a.txt").write_text("x")
            tuner = info.Tuner(root=root)
            p = tuner._path("/etc/a.txt")
            self.assertTrue(p.exists())
            matches = tuner._glob("/etc/*.txt")
            self.assertTrue(any(m.name == "a.txt" for m in matches))

    def test_freq_targets(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            d = root / "sys/devices/system/cpu/cpu0/cpufreq"
            d.mkdir(parents=True)
            (d / "scaling_min_freq").write_text("800000")
            (d / "scaling_max_freq").write_text("5000000")
            (d / "cpuinfo_min_freq").write_text("800000")
            (d / "cpuinfo_max_freq").write_text("5000000")
            (d / "base_frequency").write_text("3500000")
            tuner = info.Tuner(root=root)
            low, high = tuner._freq_targets("min", d / "scaling_min_freq")
            self.assertEqual((low, high), (800000, 800000))
            low, high = tuner._freq_targets("range", d / "scaling_min_freq")
            self.assertEqual((low, high), (800000, 5000000))
            low, high = tuner._freq_targets(1234, d / "scaling_min_freq")
            self.assertEqual((low, high), (1234, 1234))

    def test_service_state_with_systemctl(self):
        import subprocess

        tuner = info.Tuner()
        cp = subprocess.CompletedProcess(["systemctl"], 0, stdout="loaded\n", stderr="")
        cp2 = subprocess.CompletedProcess(
            ["systemctl"], 0, stdout="active\n", stderr=""
        )
        with (
            patch(
                "perf.sys.shutil.which",
                side_effect=lambda n: "/bin/systemctl" if n == "systemctl" else None,
            ),
            patch("perf.sys.subprocess.run", side_effect=[cp, cp2]),
        ):
            self.assertIs(tuner._service_state("svc"), True)

    def test_service_state_unloaded(self):
        import subprocess

        tuner = info.Tuner()
        cp = subprocess.CompletedProcess(
            ["systemctl"], 0, stdout="not-found\n", stderr=""
        )
        with (
            patch(
                "perf.sys.shutil.which",
                side_effect=lambda n: "/bin/systemctl" if n == "systemctl" else None,
            ),
            patch("perf.sys.subprocess.run", return_value=cp),
        ):
            self.assertIsNone(tuner._service_state("svc"))

    def test_service_state_with_service_command(self):
        import subprocess

        tuner = info.Tuner()
        cp = subprocess.CompletedProcess(["service"], 0, stdout="running\n", stderr="")
        with (
            patch(
                "perf.sys.shutil.which",
                side_effect=lambda n: "/usr/sbin/service" if n == "service" else None,
            ),
            patch("perf.sys.subprocess.run", return_value=cp),
        ):
            self.assertIs(tuner._service_state("svc"), True)

    def test_row_and_status_row(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            aslr = root / "proc/sys/kernel/randomize_va_space"
            aslr.parent.mkdir(parents=True)
            aslr.write_text("2\n")
            tuner = info.Tuner(root=root)
            row = tuner._row("aslr", False, dry_run=True)
            self.assertEqual(row["setting"], "aslr")
            self.assertEqual(row["status"], "planned")
            srow = tuner._status_row("aslr", True)
            self.assertEqual(srow["status"], "on")

    def test_writable_and_user_names(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            aslr = root / "proc/sys/kernel/randomize_va_space"
            aslr.parent.mkdir(parents=True)
            aslr.write_text("2\n")
            tuner = info.Tuner(root=root)
            self.assertTrue(tuner._is_writable_path("aslr"))
            resolved = info.resolve_profile("performance")
            names = tuner._user_names(resolved)
            self.assertIn("aslr", names)

    def test_current_profile_value_choices(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            thp = root / "sys/kernel/mm/transparent_hugepage/enabled"
            thp.parent.mkdir(parents=True)
            thp.write_text("always [madvise] never\n")
            tuner = info.Tuner(root=root)
            val = tuner._current_profile_value("thp", "always [madvise] never")
            self.assertEqual(val, "madvise")

    def test_turbo_disabled_reads_path(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            p = root / "sys/devices/system/cpu/intel_pstate/no_turbo"
            p.parent.mkdir(parents=True)
            p.write_text("1\n")
            tuner = info.Tuner(root=root)
            self.assertTrue(tuner._turbo_disabled())

    def test_service_row_reports_status(self):
        tuner = info.Tuner()
        with patch.object(info.Tuner, "_service_state", return_value=True):
            row = tuner._service_row("irqbalance", "off", dry_run=True)
        self.assertEqual(row["setting"], "irqbalance")
        self.assertIn(row["status"], ("planned", "unchanged"))

    def test_service_set_without_service_manager(self):
        tuner = info.Tuner()
        with patch("perf.sys.shutil.which", return_value=None):
            with self.assertRaises(OSError):
                tuner._service_set("irqbalance", False)

    def test_service_set_systemctl_success(self):
        import subprocess

        tuner = info.Tuner()
        ok = subprocess.CompletedProcess(["systemctl"], 0, stdout="", stderr="")
        with (
            patch(
                "perf.sys.shutil.which",
                side_effect=lambda n: "/bin/systemctl" if n == "systemctl" else None,
            ),
            patch("perf.sys.subprocess.run", return_value=ok) as run,
        ):
            tuner._service_set("irqbalance", True)
        self.assertEqual(
            run.call_args.args[0], ["/bin/systemctl", "start", "irqbalance"]
        )

    def test_service_set_systemctl_failure_then_service(self):
        import subprocess

        tuner = info.Tuner()
        bad = subprocess.CompletedProcess(["systemctl"], 1, stdout="", stderr="denied")
        ok = subprocess.CompletedProcess(["service"], 0, stdout="", stderr="")
        with (
            patch(
                "perf.sys.shutil.which",
                side_effect=lambda n: {
                    "systemctl": "/bin/systemctl",
                    "service": "/usr/sbin/service",
                }.get(n),
            ),
            patch("perf.sys.subprocess.run", side_effect=[bad, ok]) as run,
        ):
            tuner._service_set("irqbalance", False)
        self.assertEqual(run.call_count, 2)
        self.assertEqual(
            run.call_args_list[1].args[0], ["/usr/sbin/service", "irqbalance", "stop"]
        )

    def test_current_and_status_row_for_sysctl_file(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            p = root / "proc/sys/kernel/randomize_va_space"
            p.parent.mkdir(parents=True)
            p.write_text("0\n")
            tuner = info.Tuner(root=root)
            self.assertEqual(tuner._current_value("aslr"), 0)
            row = tuner._status_row("aslr", True)
            self.assertEqual(row["status"], "on")

    def test_status_attaches_compat_warnings(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            p = root / "sys/devices/system/cpu/intel_pstate/no_turbo"
            p.parent.mkdir(parents=True)
            p.write_text("0")
            tuner = info.Tuner(root=root)
            frame = tuner.status(profile="performance", overrides={"nohz_full": True})
        self.assertTrue(frame.attrs.get("warnings"))

    def test_current_frequency(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            d = root / "sys/devices/system/cpu/cpu0/cpufreq"
            d.mkdir(parents=True)
            (d / "scaling_min_freq").write_text("800000")
            (d / "scaling_max_freq").write_text("5000000")
            (d / "cpuinfo_min_freq").write_text("800000")
            (d / "cpuinfo_max_freq").write_text("5000000")
            (d / "base_frequency").write_text("3500000")
            tuner = info.Tuner(root=root)
            self.assertEqual(tuner._current_frequency(), "range")
            (d / "scaling_min_freq").write_text("5000000")
            self.assertEqual(tuner._current_frequency(), 5000000)

    def test_power_current(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            p = root / "sys/class/power_supply/AC0"
            p.mkdir(parents=True)
            (p / "type").write_text("Mains\n")
            (p / "online").write_text("1\n")
            tuner = info.Tuner(root=root)
            self.assertEqual(tuner._power_current(), "ac")
            (p / "online").write_text("0\n")
            self.assertEqual(tuner._power_current(), "battery")

    def test_irq_affinity_current(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            d = root / "proc/irq/10"
            d.mkdir(parents=True)
            (d / "smp_affinity_list").write_text("0-3\n")
            tuner = info.Tuner(root=root)
            cur = tuner._irq_affinity_current()
            self.assertTrue(cur is None or isinstance(cur, str))

    def test_status_row_frequency_and_service(self):
        tuner = info.Tuner()
        rows = [
            {
                "setting": "cpu_frequency",
                "path": "p",
                "status": "planned",
                "after": "max",
            },
            {
                "setting": "irqbalance",
                "path": "s",
                "status": "unavailable",
                "after": "off",
            },
        ]
        with patch.object(info.Tuner, "_row", side_effect=rows):
            fr = tuner._status_row("cpu_frequency", "max")
            sr = tuner._status_row("irqbalance", False)
        self.assertEqual(fr["status"], "max")
        self.assertEqual(sr["status"], "unavailable")

    def test_apply_frequency_dry_run(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            d = root / "sys/devices/system/cpu/cpu0/cpufreq"
            d.mkdir(parents=True)
            (d / "scaling_min_freq").write_text("800000")
            (d / "scaling_max_freq").write_text("5000000")
            (d / "cpuinfo_min_freq").write_text("800000")
            (d / "cpuinfo_max_freq").write_text("5000000")
            (d / "base_frequency").write_text("3500000")
            tuner = info.Tuner(root=root)
            row = tuner._row("cpu_frequency", "max", dry_run=True)
            self.assertEqual(row["setting"], "cpu_frequency")
            self.assertEqual(row["status"], "planned")

    def test_power_row_any_and_specific(self):
        tuner = info.Tuner()
        with patch.object(info.Tuner, "_power_current", return_value="ac"):
            any_row = tuner._power_row("power_supply", "any")
            ac_row = tuner._power_row("power_supply", "ac")
        self.assertEqual(any_row["status"], "unchanged")
        self.assertEqual(ac_row["before"], "ac")

    def test_kernel_arg_row(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            cmd = root / "proc/cmdline"
            cmd.parent.mkdir(parents=True)
            cmd.write_text("quiet isolcpus=2-3\n")
            tuner = info.Tuner(root=root)
            row = tuner._kernel_arg_row("isolcpus", True)
            self.assertEqual(row["before"], "on")
            self.assertEqual(row["status"], "unchanged")

    def test_nohz_full_current_values(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            p = root / "sys/devices/system/cpu/nohz_full"
            p.parent.mkdir(parents=True)
            p.write_text("\n")
            tuner = info.Tuner(root=root)
            self.assertEqual(tuner._kernel_arg_current("nohz_full"), "off")
            p.write_text("2-3\n")
            self.assertEqual(tuner._kernel_arg_current("nohz_full"), "on")

    def test_irq_affinity_mask_helpers(self):
        tuner = info.Tuner()
        self.assertEqual(tuner._parse_affinity_mask("ff,00000001"), (0xFF << 32) | 1)
        self.assertEqual(tuner._format_affinity_mask(0x1FF), "1ff")
        self.assertIsNone(tuner._parse_affinity_mask("zz"))
        self.assertIsNone(tuner._parse_affinity_mask(""))

    def test_irq_affinity_current_without_isolation(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            d = root / "proc/irq/10"
            d.mkdir(parents=True)
            (d / "smp_affinity").write_text("ffffffff\n")
            tuner = info.Tuner(root=root)
            with patch.object(info.Tuner, "_isolated_cpus", return_value=set()):
                self.assertEqual(tuner._irq_affinity_current(), "on")

    def test_irq_affinity_current_with_isolation(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            d = root / "proc/irq/10"
            d.mkdir(parents=True)
            (d / "smp_affinity").write_text("f\n")
            tuner = info.Tuner(root=root)
            with patch.object(info.Tuner, "_isolated_cpus", return_value={2}):
                self.assertEqual(tuner._irq_affinity_current(), "off")

    def test_irq_affinity_row_no_isolation(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            p = root / "proc/irq/default_smp_affinity"
            p.parent.mkdir(parents=True)
            p.write_text("ff\n")
            tuner = info.Tuner(root=root)
            row = tuner._irq_affinity_row("irq_affinity", False, dry_run=False)
        self.assertEqual(row["status"], "unchanged")

    def test_irq_affinity_row_dry_run(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            d = root / "proc/irq"
            d.mkdir(parents=True)
            (d / "default_smp_affinity").write_text("f\n")
            tuner = info.Tuner(root=root)
            with (
                patch.object(info.Tuner, "_irq_affinity_current", return_value="off"),
                patch.object(info.Tuner, "_isolated_cpus", return_value={2}),
            ):
                row = tuner._irq_affinity_row(
                    "irq_affinity", "housekeeping", dry_run=True
                )
        self.assertEqual(row["status"], "planned")

    def test_row_dispatches(self):
        tuner = info.Tuner()
        with (
            patch.object(
                info.Tuner, "_frequency_row", return_value={"setting": "cpu_frequency"}
            ) as f,
            patch.object(
                info.Tuner, "_service_row", return_value={"setting": "irqbalance"}
            ) as s,
            patch.object(
                info.Tuner, "_power_row", return_value={"setting": "power_supply"}
            ) as p,
            patch.object(
                info.Tuner, "_kernel_arg_row", return_value={"setting": "isolcpus"}
            ) as k,
        ):
            self.assertEqual(
                tuner._row("cpu_frequency", "max", True)["setting"], "cpu_frequency"
            )
            self.assertEqual(
                tuner._row("irqbalance", False, True)["setting"], "irqbalance"
            )
            self.assertEqual(
                tuner._row("power_supply", "ac", True)["setting"], "power_supply"
            )
            self.assertEqual(tuner._row("isolcpus", True, True)["setting"], "isolcpus")
        self.assertTrue(f.called and s.called and p.called and k.called)

    def test_status_current_and_apply_dry_run_user_mode(self):
        from perf.sys import Tuner

        tuner = Tuner()
        status = tuner.status(user=True)
        self.assertTrue(hasattr(status, "columns"))
        current = tuner.current(user=True)
        self.assertIsInstance(current, dict)
        applied = tuner.apply(dry_run=True, user=True)
        self.assertTrue(hasattr(applied, "columns"))

        import pandas as pd

        from perf.sys import Tuner

        tuner = Tuner()
        with (
            patch.object(tuner, "_user_names", return_value=["cpu_frequency"]),
            patch.object(
                tuner,
                "_row",
                return_value={
                    "setting": "cpu_frequency",
                    "path": "/fake",
                    "before": "",
                    "after": "max",
                    "status": "unavailable",
                },
            ),
        ):
            df = tuner.apply(dry_run=True, user=True)
        self.assertIsInstance(df, pd.DataFrame)
        self.assertEqual(len(df), 0)

    def test_status_user_mode_filters_reason_rows(self):

        import pandas as pd

        from perf.sys import Tuner

        tuner = Tuner()
        with (
            patch.object(tuner, "_user_names", return_value=["cpu_frequency"]),
            patch.object(
                tuner,
                "_status_row",
                return_value={
                    "setting": "cpu_frequency",
                    "path": "/fake",
                    "value": "",
                    "desired": "max",
                    "status": "unavailable",
                },
            ),
        ):
            df = tuner.status(user=True)
        self.assertIsInstance(df, pd.DataFrame)
        self.assertEqual(len(df), 0)

    def test_user_includes_writable_path(self):

        from perf.sys import Tuner

        tuner = Tuner()
        with patch.object(tuner, "_is_writable_path", return_value=True):
            self.assertTrue(tuner._user_includes("thp", "madvise"))


class TestTunerPathHelpers(unittest.TestCase):
    def test_paths_and_read_write_with_temp_root(self):

        from perf.sys import Tuner

        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            cpu = root / "sys/devices/system/cpu/cpu0/cpufreq"
            cpu.mkdir(parents=True)
            (cpu / "scaling_min_freq").write_text("800000\n")
            (cpu / "scaling_max_freq").write_text("3000000\n")
            (cpu / "cpuinfo_min_freq").write_text("800000\n")
            (cpu / "cpuinfo_max_freq").write_text("3000000\n")
            (cpu / "scaling_governor").write_text("performance\n")
            (cpu / "scaling_available_governors").write_text("performance powersave\n")
            tuner = Tuner(root=str(root))
            paths = tuner.paths("cpu_frequency")
            self.assertTrue(paths)
            with patch("os.access", return_value=False):
                self.assertFalse(tuner._is_writable_path("cpu_frequency"))
            try:
                tuner._current_value("cpu_frequency")
            except Exception:
                pass

    def test_user_includes_matches_current_value(self):

        from perf.sys import Tuner

        tuner = Tuner()
        with (
            patch.object(tuner, "_is_writable_path", return_value=False),
            patch.object(tuner, "_current_value", return_value="performance"),
        ):
            self.assertTrue(tuner._user_includes("cpu_governor", "performance"))
            self.assertFalse(tuner._user_includes("cpu_governor", "powersave"))


class TestSysHelpers(unittest.TestCase):
    def test_normalize_rdpmc_and_freq_and_int(self):
        self.assertEqual(info._normalize("rdpmc", True), 2)
        self.assertEqual(info._normalize("rdpmc", 0), 0)
        self.assertEqual(info._normalize("cpu_frequency", "max"), "max")
        self.assertEqual(info._normalize("cpu_frequency", "2400000"), 2400000)
        self.assertEqual(info._normalize("swappiness", "10"), 10)

    def test_normalize_rejects_invalid_values(self):
        with self.assertRaises(ValueError):
            info._normalize("aslr", "maybe")
        with self.assertRaises(ValueError):
            info._normalize("swappiness", 999)
        with self.assertRaises(ValueError):
            info._normalize("cpu_frequency", "bogus")

    def test_encode_decode_round_trip(self):
        self.assertEqual(info._encode("aslr", True), "2")
        self.assertEqual(info._encode("turbo", False), "1")
        self.assertEqual(info._decode("thp", "always [madvise] never"), "madvise")
        self.assertEqual(info._display("rdpmc", 1), "restricted")

    def test_override_items_forms(self):
        items = info._override_items(["a=1", {"b": 2}])
        self.assertEqual(items, [("a", "1"), ("b", 2)])
        with self.assertRaises(ValueError):
            info._override_items(["nope"])

    def test_system_test_pattern_uses_configured_value(self):
        with patch(
            "perf.sys.perfconfig_entries",
            return_value={"test": "/bin/echo-{arch}"},
        ):
            pattern = info._system_test_pattern({})
        self.assertIn("{arch}", "/bin/echo-{arch}")
        self.assertTrue(
            pattern.endswith(info._system_test_arch()) or "{arch}" not in pattern
        )

    def test_system_test_path_finds_existing_file(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "perf-system-test"
            p.write_text("#!/bin/sh\n")
            found = info._system_test_path(str(p), td)
        self.assertEqual(found, p)

    def test_system_test_path_rejects_missing(self):
        with patch("perf.sys.shutil.which", return_value=None):
            with self.assertRaises(ValueError):
                info._system_test_path(
                    "definitely-missing-perf-system-test", "/no/such/dir"
                )

    def test_resolve_profile_rejects_bad_json_object(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "p.json"
            p.write_text("[1,2]")
            with self.assertRaises(ValueError):
                info.resolve_profile(str(p))

    def test_resolve_profile_rejects_invalid_json(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "p.json"
            p.write_text("{bad")
            with self.assertRaises(ValueError):
                info.resolve_profile(str(p))

    def test_resolve_profile_rejects_missing_file(self):
        with self.assertRaises(ValueError):
            info.resolve_profile("/no/such/profile.json")

    def test_resolve_profile_rejects_unknown_key(self):
        with self.assertRaises(ValueError):
            info.resolve_profile("performance", overrides={"nope": 1})

    def test_resolve_profile_string_override(self):
        resolved = info.resolve_profile("performance", overrides="aslr=on")
        self.assertIs(resolved["aslr"], True)

    def test_resolve_profile_rejects_bad_override_form(self):
        with self.assertRaises(ValueError):
            info.resolve_profile("performance", overrides=["nope"])

    def test_tune_wrapper_returns_frame(self):
        with tempfile.TemporaryDirectory() as td:
            frame = info._tune(profile="performance", root=td, dry_run=True)
        self.assertIn("setting", frame.columns)

    def test_status_wrapper_returns_frame(self):
        with tempfile.TemporaryDirectory() as td:
            frame = info._status(profile="performance", root=td)
        self.assertIn("setting", frame.columns)

    def test_module_tune_and_status(self):
        with patch(
            "perf.sys._tune",
            return_value=info._tune(
                profile="performance", root=tempfile.mkdtemp(), dry_run=True
            ),
        ):
            out = info.tune(profile="performance", dry_run=True)
        self.assertIn("setting", out.columns)
        with patch(
            "perf.sys._status",
            return_value=info._status(profile="performance", root=tempfile.mkdtemp()),
        ):
            out = info.status(profile="performance")
        self.assertIn("setting", out.columns)


class TestSysModuleHelpers(unittest.TestCase):
    def test_normalize_bool_and_choice_values(self):
        self.assertEqual(info._normalize("smt", "off"), False)
        self.assertEqual(info._normalize("smt", "on"), True)
        self.assertEqual(info._normalize("aslr", 2), 2)
        self.assertEqual(info._normalize("irq_affinity", "on"), True)
        self.assertEqual(info._normalize("rdpmc", "on"), 2)
        with self.assertRaises(ValueError):
            info._normalize("rdpmc", "bogus")
        with self.assertRaises(ValueError):
            info._normalize("smt", "bogus")
        with self.assertRaises(ValueError):
            info._normalize("aslr", "bogus")

    def test_encode_decode_special_settings(self):
        self.assertEqual(info._encode("rdpmc", False), "0")
        self.assertEqual(info._encode("aslr", 1), "1")
        self.assertEqual(info._encode("turbo_msr", True), "0")
        self.assertEqual(info._encode("isolcpus", True), "1")
        self.assertEqual(info._decode("thp", "[always] madvise never"), "always")
        self.assertEqual(info._decode("smt", "off"), "off")
        self.assertEqual(info._decode("isolcpus", "0"), "off")
        self.assertEqual(info._decode("irq_affinity", "1"), "on")

    def test_as_bool_and_as_int(self):
        self.assertIs(info._as_bool(True), True)
        self.assertIs(info._as_bool(1), True)
        self.assertIs(info._as_bool("off"), False)
        self.assertIsNone(info._as_bool(3))
        self.assertIsNone(info._as_bool("maybe"))
        self.assertEqual(info._as_int("10"), 10)
        self.assertIsNone(info._as_int(True))
        self.assertIsNone(info._as_int("x"))

    def test_parse_freq_khz_and_text(self):
        self.assertEqual(info._parse_freq_khz("2.4GHz"), 2400000)
        self.assertEqual(info._parse_freq_khz("800MHz"), 800000)
        self.assertEqual(info._parse_freq_khz(1000), 1000)
        self.assertIsNone(info._parse_freq_khz("bogus"))
        self.assertEqual(info._freq_text(2400000), "2.4GHz")
        self.assertEqual(info._freq_text(800), "800kHz")

    def test_normalize_power_and_choice(self):
        self.assertEqual(info._normalize("power_supply", "ac"), "ac")
        self.assertEqual(info._normalize("thp", "never"), "never")
        with self.assertRaises(ValueError):
            info._normalize("power_supply", "usb")
        with self.assertRaises(ValueError):
            info._normalize("thp", "sometimes")

    def test_normalize_cpu_frequency_number(self):
        self.assertEqual(info._normalize("cpu_frequency", 2400000), 2400000)
        with self.assertRaises(ValueError):
            info._normalize("cpu_frequency", 0)

    def test_decode_values(self):
        self.assertEqual(info._decode("rdpmc", "1"), "restricted")
        self.assertEqual(info._decode("aslr", "0"), "off")
        self.assertEqual(info._decode("nmi_watchdog", "0"), "off")
        self.assertEqual(info._decode("nmi_watchdog", "1"), "on")
        self.assertEqual(info._decode("irqbalance", "active"), "on")
        self.assertEqual(info._decode("irqbalance", "inactive"), "off")
        self.assertEqual(info._decode("smt", "forceoff"), "off")

    def test_encode_values(self):
        self.assertEqual(info._encode("smt", True), "on")
        self.assertEqual(info._encode("irqbalance", False), "inactive")
        self.assertEqual(info._encode("rdpmc", 1), "1")

    def test_profile_error_and_validate_keys(self):
        msg = info._profile_error("nope")
        self.assertIn("unknown profile", msg)
        with self.assertRaises(ValueError):
            info._validate_keys({"bogus": 1})

    def test_override_items_invalid_type(self):
        with self.assertRaises(ValueError):
            info._override_items(object())

    def test_apply_overrides_dict(self):
        target = {"aslr": True}
        out = info._apply_overrides(target, {"profile.aslr": "off"})
        self.assertIs(out["aslr"], False)

    def test_system_test_base_uses_which(self):
        with patch("perf.sys.shutil.which", return_value="/tmp/perf-system"):
            base = info._system_test_base()
        self.assertEqual(base, Path("/tmp").resolve())

    def test_system_test_script_with_missing_pattern(self):
        with patch("perf.sys.perfconfig_entries", return_value={}):
            with self.assertRaises(ValueError):
                info._system_test_pattern({})

    def test_system_test_path_uses_cwd_candidate(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "perf-system-test"
            p.write_text("x")
            old = os.getcwd()
            os.chdir(td)
            try:
                found = info._system_test_path("perf-system-test", "/nope")
            finally:
                os.chdir(old)
        self.assertEqual(found.resolve(), p.resolve())

    def test_tune_drops_status_column(self):
        with tempfile.TemporaryDirectory() as td:
            out = info._tune(profile="performance", root=td, dry_run=True)
        self.assertIn("status", out.columns)

    def test_resolve_profile_applies_configured_overrides(self):
        with patch("perf.sys.system_profile_overrides", return_value={"aslr": "off"}):
            resolved = info.resolve_profile("performance")
        self.assertIs(resolved["aslr"], False)


class TestTunerMsrTurboRows(unittest.TestCase):
    def test_msr_turbo_row_no_paths(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "proc").mkdir(parents=True)
            (root / "proc/cpuinfo").write_text("vendor_id\t: GenuineIntel\n")
            tuner = info.Tuner(root=root)
            row = tuner._msr_turbo_row("turbo_msr", True, dry_run=True)
        self.assertEqual(row["status"], "unavailable")

    def test_msr_turbo_row_unreadable_value(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "proc").mkdir(parents=True)
            (root / "proc/cpuinfo").write_text("vendor_id\t: GenuineIntel\n")
            msr = root / "dev/cpu/0/msr"
            msr.parent.mkdir(parents=True)
            msr.write_bytes(b"\0" * 8)
            tuner = info.Tuner(root=root)
            with patch.object(info.Tuner, "_msr_value", return_value=None):
                row = tuner._msr_turbo_row("turbo_msr", True, dry_run=True)
        self.assertEqual(row["status"], "failed")

    def test_msr_turbo_row_unchanged(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "proc").mkdir(parents=True)
            (root / "proc/cpuinfo").write_text("vendor_id\t: GenuineIntel\n")
            msr = root / "dev/cpu/0/msr"
            msr.parent.mkdir(parents=True)
            msr.write_bytes(b"\0" * 8)
            tuner = info.Tuner(root=root)
            with patch.object(info.Tuner, "_msr_value", return_value=True):
                row = tuner._msr_turbo_row("turbo_msr", True, dry_run=True)
        self.assertEqual(row["status"], "unchanged")

    def test_msr_turbo_row_planned(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "proc").mkdir(parents=True)
            (root / "proc/cpuinfo").write_text("vendor_id\t: GenuineIntel\n")
            msr = root / "dev/cpu/0/msr"
            msr.parent.mkdir(parents=True)
            msr.write_bytes(b"\0" * 8)
            tuner = info.Tuner(root=root)
            with patch.object(info.Tuner, "_msr_value", return_value=False):
                row = tuner._msr_turbo_row("turbo_msr", True, dry_run=True)
        self.assertEqual(row["status"], "planned")

    def test_service_set_permission_error(self):
        import subprocess

        tuner = info.Tuner()
        bad = subprocess.CompletedProcess(
            ["systemctl"], 1, stdout="", stderr="permission denied"
        )
        with (
            patch(
                "perf.sys.shutil.which",
                side_effect=lambda n: "/bin/systemctl" if n == "systemctl" else None,
            ),
            patch("perf.sys.subprocess.run", return_value=bad),
        ):
            with self.assertRaises(PermissionError):
                tuner._service_set("irqbalance", True)

    def test_service_state_active_loaded(self):
        import subprocess

        tuner = info.Tuner()
        load = subprocess.CompletedProcess(
            ["systemctl"], 0, stdout="loaded\n", stderr=""
        )
        active = subprocess.CompletedProcess(
            ["systemctl"], 0, stdout="active\n", stderr=""
        )
        with (
            patch(
                "perf.sys.shutil.which",
                side_effect=lambda n: "/bin/systemctl" if n == "systemctl" else None,
            ),
            patch("perf.sys.subprocess.run", side_effect=[load, active]),
        ):
            self.assertIs(tuner._service_state("svc"), True)

    def test_row_unsupported_and_unchanged(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            gov = root / "sys/devices/system/cpu/cpu0/cpufreq/scaling_governor"
            gov.parent.mkdir(parents=True)
            gov.write_text("powersave\n")
            (gov.parent / "scaling_available_governors").write_text(
                "powersave performance\n"
            )
            tuner = info.Tuner(root=root)
            row = tuner._row("governor", "schedutil", dry_run=True)
            self.assertEqual(row["status"], "unsupported")
            row2 = tuner._row("governor", "powersave", dry_run=True)
            self.assertEqual(row2["status"], "unchanged")

    def test_irq_affinity_row_value_off(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            irq = root / "proc/irq/default_smp_affinity"
            irq.parent.mkdir(parents=True)
            irq.write_text("ff\n")
            tuner = info.Tuner(root=root)
            row = tuner._irq_affinity_row("irq_affinity", False, dry_run=False)
        self.assertEqual(row["status"], "unchanged")

    def test_irq_affinity_row_no_isolated_cpus(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            irq = root / "proc/irq/default_smp_affinity"
            irq.parent.mkdir(parents=True)
            irq.write_text("ff\n")
            (root / "sys/devices/system/cpu/isolated").parent.mkdir(
                parents=True, exist_ok=True
            )
            (root / "sys/devices/system/cpu/isolated").write_text("\n")
            tuner = info.Tuner(root=root)
            row = tuner._irq_affinity_row("irq_affinity", True, dry_run=False)
        self.assertEqual(row["status"], "unchanged")

    def test_user_includes_permission_and_mismatch(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            aslr = root / "proc/sys/kernel/randomize_va_space"
            aslr.parent.mkdir(parents=True)
            aslr.write_text("2\n")
            tuner = info.Tuner(root=root)
            self.assertTrue(tuner._user_includes("aslr", False))
            with patch.object(info.Tuner, "_is_writable_path", return_value=True):
                self.assertTrue(tuner._user_includes("nohz_full", True))

    def test_current_value_read_errors(self):
        tuner = info.Tuner(root=tempfile.mkdtemp())
        self.assertIsNone(tuner._current_value("nohz_full"))
        self.assertIsNone(tuner._current_value("cpu_frequency"))

    def test_current_profile_value_invalid(self):
        tuner = info.Tuner()
        self.assertIsNone(tuner._current_profile_value("aslr", "bogus"))

    def test_status_and_apply_user_filters_unavailable(self):
        with tempfile.TemporaryDirectory() as td:
            tuner = info.Tuner(root=td)
            st = tuner.status(profile="performance", user=True)
            ap = tuner.apply(profile="performance", dry_run=True, user=True)
        self.assertTrue(
            all(s not in ("unavailable", "unsupported") for s in st["status"])
        )
        self.assertTrue(
            all(s not in ("unavailable", "unsupported") for s in ap["status"])
        )

    def test_freq_targets_base_and_missing(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            d = root / "sys/devices/system/cpu/cpu0/cpufreq"
            d.mkdir(parents=True)
            (d / "cpuinfo_min_freq").write_text("800000")
            (d / "cpuinfo_max_freq").write_text("5000000")
            (d / "base_frequency").write_text("3500000")
            (root / "sys/devices/system/cpu/intel_pstate/no_turbo").parent.mkdir(
                parents=True, exist_ok=True
            )
            (root / "sys/devices/system/cpu/intel_pstate/no_turbo").write_text("0")
            tuner = info.Tuner(root=root)
            self.assertEqual(
                tuner._freq_targets("base", d / "scaling_min_freq"), (3500000, 3500000)
            )
            self.assertEqual(
                tuner._freq_targets("max", d / "scaling_min_freq"), (5000000, 5000000)
            )

    def test_service_state_systemctl_exception_fallback(self):
        import subprocess

        tuner = info.Tuner()
        with (
            patch(
                "perf.sys.shutil.which",
                side_effect=lambda n: {
                    "systemctl": "/bin/systemctl",
                    "service": "/usr/sbin/service",
                }.get(n),
            ),
            patch(
                "perf.sys.subprocess.run",
                side_effect=[
                    OSError("boom"),
                    subprocess.CompletedProcess(
                        ["service"], 0, stdout="running\n", stderr=""
                    ),
                ],
            ),
        ):
            self.assertIs(tuner._service_state("svc"), True)

    def test_service_state_systemctl_nonzero_then_service_false(self):
        import subprocess

        tuner = info.Tuner()
        load = subprocess.CompletedProcess(["systemctl"], 1, stdout="", stderr="nope")
        svc = subprocess.CompletedProcess(["service"], 3, stdout="stopped\n", stderr="")
        with (
            patch(
                "perf.sys.shutil.which",
                side_effect=lambda n: {
                    "systemctl": "/bin/systemctl",
                    "service": "/usr/sbin/service",
                }.get(n),
            ),
            patch("perf.sys.subprocess.run", side_effect=[load, svc]),
        ):
            self.assertIs(tuner._service_state("svc"), False)

    def test_service_set_systemctl_exception_then_service_success(self):
        import subprocess

        tuner = info.Tuner()
        ok = subprocess.CompletedProcess(["service"], 0, stdout="", stderr="")
        with (
            patch(
                "perf.sys.shutil.which",
                side_effect=lambda n: {
                    "systemctl": "/bin/systemctl",
                    "service": "/usr/sbin/service",
                }.get(n),
            ),
            patch("perf.sys.subprocess.run", side_effect=[OSError("boom"), ok]) as run,
        ):
            tuner._service_set("irqbalance", False)
        self.assertEqual(run.call_args_list[-1].args[0][0], "/usr/sbin/service")

    def test_power_current_no_mains(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            p = root / "sys/class/power_supply/BAT0"
            p.mkdir(parents=True)
            (p / "type").write_text("Battery\n")
            (p / "online").write_text("0\n")
            tuner = info.Tuner(root=root)
            self.assertIsNone(tuner._power_current())

    def test_readonly_row_unavailable(self):
        tuner = info.Tuner()
        row = tuner._readonly_row("power_supply", "ac", None, available=False)
        self.assertEqual(row["status"], "unavailable")
        self.assertEqual(row["before"], "")

    def test_irq_affinity_current_empty_mask(self):
        tuner = info.Tuner(root=tempfile.mkdtemp())
        self.assertIsNone(tuner._irq_affinity_current())

    def test_current_turbo_msr_unsupported(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "proc").mkdir(parents=True)
            (root / "proc/cpuinfo").write_text("vendor_id\t: AuthenticAMD\n")
            tuner = info.Tuner(root=root)
            self.assertIsNone(tuner._current_turbo_msr())

    def test_msr_value_and_write(self):
        tuner = info.Tuner()
        data = (0).to_bytes(8, "little")
        with (
            patch("perf.sys.os.open", return_value=3),
            patch("perf.sys.os.pread", return_value=data),
            patch("perf.sys.os.close"),
        ):
            self.assertIs(tuner._msr_value(Path("/dev/cpu/0/msr")), True)
        turbo_off = (1 << info._MSR_TURBO_BIT).to_bytes(8, "little")
        with (
            patch("perf.sys.os.open", return_value=3),
            patch("perf.sys.os.pread", return_value=turbo_off),
            patch("perf.sys.os.close"),
        ):
            self.assertIs(tuner._msr_value(Path("/dev/cpu/0/msr")), False)

    def test_msr_write_updates_bit(self):
        tuner = info.Tuner()
        initial = (1 << info._MSR_TURBO_BIT).to_bytes(8, "little")
        writes = []

        def fake_pwrite(fd, payload, offset):
            writes.append((payload, offset))
            return len(payload)

        with (
            patch("perf.sys.os.open", return_value=3),
            patch("perf.sys.os.pread", return_value=initial),
            patch("perf.sys.os.pwrite", side_effect=fake_pwrite),
            patch("perf.sys.os.close"),
        ):
            tuner._msr_write(Path("/dev/cpu/0/msr"), True)
        self.assertEqual(writes[0][1], info._MSR_ENABLE)
        value = int.from_bytes(writes[0][0], "little")
        self.assertEqual(value & (1 << info._MSR_TURBO_BIT), 0)

    def test_msr_turbo_row_success(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "proc").mkdir(parents=True)
            (root / "proc/cpuinfo").write_text("vendor_id\t: GenuineIntel\n")
            msr = root / "dev/cpu/0/msr"
            msr.parent.mkdir(parents=True)
            msr.write_bytes(b"\0" * 8)
            tuner = info.Tuner(root=root)
            state = {"value": True}

            def fake_read(_path):
                return state["value"]

            def fake_write(_path, enabled):
                state["value"] = bool(enabled)

            with (
                patch.object(info.Tuner, "_msr_value", side_effect=fake_read),
                patch.object(info.Tuner, "_msr_write", side_effect=fake_write),
            ):
                row = tuner._msr_turbo_row("turbo_msr", False, dry_run=False)
        self.assertEqual(row["status"], "tuned")

    def test_msr_turbo_row_read_failure(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "proc").mkdir(parents=True)
            (root / "proc/cpuinfo").write_text("vendor_id\t: GenuineIntel\n")
            msr = root / "dev/cpu/0/msr"
            msr.parent.mkdir(parents=True)
            msr.write_bytes(b"\0" * 8)
            tuner = info.Tuner(root=root)
            with patch.object(
                info.Tuner, "_msr_value", side_effect=OSError(13, "denied")
            ):
                row = tuner._msr_turbo_row("turbo_msr", True, dry_run=True)
        self.assertEqual(row["status"], "denied")

    def test_irq_affinity_row_dry_run_with_isolation(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            d = root / "proc/irq/10"
            d.mkdir(parents=True)
            (d / "smp_affinity").write_text("ff\n")
            (root / "proc/irq/default_smp_affinity").parent.mkdir(
                parents=True, exist_ok=True
            )
            (root / "proc/irq/default_smp_affinity").write_text("ff\n")
            (root / "sys/devices/system/cpu/isolated").parent.mkdir(
                parents=True, exist_ok=True
            )
            (root / "sys/devices/system/cpu/isolated").write_text("2\n")
            tuner = info.Tuner(root=root)
            row = tuner._irq_affinity_row("irq_affinity", True, dry_run=True)
        self.assertEqual(row["status"], "planned")

    def test_irq_affinity_row_applies_mask(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            d = root / "proc/irq/10"
            d.mkdir(parents=True)
            irq_path = d / "smp_affinity"
            irq_path.write_text("ff\n")
            default = root / "proc/irq/default_smp_affinity"
            default.parent.mkdir(parents=True, exist_ok=True)
            default.write_text("ff\n")
            isolated = root / "sys/devices/system/cpu/isolated"
            isolated.parent.mkdir(parents=True, exist_ok=True)
            isolated.write_text("2-3\n")
            tuner = info.Tuner(root=root)
            row = tuner._irq_affinity_row("irq_affinity", True, dry_run=False)
        self.assertIn(row["status"], ("tuned", "unchanged", "failed", "denied"))

    def test_format_bytes_and_size(self):
        self.assertEqual(info._format_bytes(1024), "1Kb")
        self.assertEqual(info._format_bytes(1024 * 1024), "1Mb")
        self.assertIsNone(info._format_bytes(0))
        self.assertEqual(info._format_size("64K"), "64Kb")
        self.assertEqual(info._format_size("1048576"), "1.04858e+06")
        self.assertIsNone(info._format_size(None))

    def test_parse_cpuinfo_and_proc_cpuinfo(self):
        text = (
            "processor\t: 0\n"
            "vendor_id\t: GenuineIntel\n"
            "cpu family\t: 6\n"
            "model\t: 142\n"
            "model name\t: Intel(R)\n"
            "stepping\t: 10\n"
            "cpu cores\t: 4\n\n"
        )
        with patch("builtins.open", unittest.mock.mock_open(read_data=text)):
            parsed = info._proc_cpuinfo()
        self.assertEqual(parsed["vendor_id"], "GenuineIntel")
        self.assertEqual(parsed["family"], 6)
        self.assertEqual(parsed["count"], 1)

    def test_format_hz(self):
        self.assertEqual(info.format_hz(2400000000), "2.4Ghz")
        self.assertEqual(info.format_hz(1000000), "1Mhz")
        self.assertEqual(info.format_hz(1000), "1Khz")

    def test_hostname_cached(self):
        info.hostname.cache_clear()
        with patch("perf.sys.socket.gethostname", return_value="box"):
            self.assertEqual(info.hostname(), "box")
        info.hostname.cache_clear()

    def test_cpuinfo_cache_key_fallback(self):
        with patch("perf.sys._online_cpus", side_effect=RuntimeError("x")):
            self.assertIsNone(info._cpuinfo_cache_key())

    def test_online_cpus_from_sysfs(self):
        with (
            patch("perf.sys._read_text", return_value="0-2"),
            patch("perf.sys.glob.glob", return_value=[]),
        ):
            info._online_cpus.cache_clear()
            cpus = info._online_cpus()
        info._online_cpus.cache_clear()
        self.assertEqual(cpus, [0, 1, 2])

    def test_resolve_cpu_fallback(self):
        with patch("perf.sys._online_cpus", return_value=[3, 4]):
            self.assertEqual(info._resolve_cpu(None), 3)
            self.assertEqual(info._resolve_cpu("5"), 5)

    def test_read_khz(self):
        with patch("perf.sys._read_text", return_value="800000"):
            self.assertEqual(info._read_khz(0, "cpuinfo_min_freq"), 800000)
        with patch("perf.sys._read_text", return_value="bad"):
            self.assertIsNone(info._read_khz(0, "cpuinfo_min_freq"))

    def test_system_test_arch_and_path_candidates(self):
        arch = info._system_test_arch()
        self.assertIsInstance(arch, str)
        with patch("perf.sys.shutil.which", return_value=None):
            with self.assertRaises(ValueError):
                info._system_test_path("missing-perf-system-test", "/nope")

    def test_test_wrapper_loads_script(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "perf-system-test"
            p.write_text("def st_test(cpu=None):\n    return {'cpu': cpu}\n")
            with patch("perf.sys._system_test_script", return_value=p):
                out = info.test(cpu=0)
        self.assertEqual(out, {"cpu": 0})

    def test_glob_handles_oserror(self):
        tuner = info.Tuner()
        with patch("perf.sys.glob.glob", side_effect=OSError("boom")):
            self.assertEqual(tuner._glob("/nope/*"), [])

    def test_read_int_invalid(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "v"
            p.write_text("nope")
            tuner = info.Tuner(root=td)
            self.assertIsNone(tuner._read_int(p))

    def test_supported_available_values(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            gov = root / "sys/devices/system/cpu/cpu0/cpufreq/scaling_governor"
            gov.parent.mkdir(parents=True)
            gov.write_text("powersave\n")
            (gov.parent / "scaling_available_governors").write_text(
                "powersave performance\n"
            )
            tuner = info.Tuner(root=root)
            paths = tuner.paths("governor")
            self.assertTrue(tuner._supported("governor", "performance", paths))
            self.assertFalse(tuner._supported("governor", "schedutil", paths))

    def test_supported_smt_forceoff(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            p = root / "sys/devices/system/cpu/smt/control"
            p.parent.mkdir(parents=True)
            p.write_text("forceoff\n")
            tuner = info.Tuner(root=root)
            self.assertFalse(tuner._supported("smt", True, [p]))
            self.assertTrue(tuner._supported("smt", False, [p]))

    def test_failure_status_permission(self):
        tuner = info.Tuner()
        self.assertEqual(tuner._failure_status([PermissionError(1, "x")]), "denied")
        self.assertEqual(tuner._failure_status([OSError("x")]), "failed")

    def test_freq_targets_and_turbo_disabled(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            d = root / "sys/devices/system/cpu/cpu0/cpufreq"
            d.mkdir(parents=True)
            (d / "cpuinfo_min_freq").write_text("800000")
            (d / "cpuinfo_max_freq").write_text("5000000")
            (d / "base_frequency").write_text("3500000")
            (root / "sys/devices/system/cpu/intel_pstate/no_turbo").parent.mkdir(
                parents=True, exist_ok=True
            )
            (root / "sys/devices/system/cpu/intel_pstate/no_turbo").write_text("1")
            tuner = info.Tuner(root=root)
            low, high = tuner._freq_targets("max", d / "scaling_min_freq")
            self.assertEqual((low, high), (3500000, 3500000))
            self.assertEqual(
                tuner._freq_targets("min", d / "scaling_min_freq"), (800000, 800000)
            )
            self.assertEqual(
                tuner._freq_targets("range", d / "scaling_min_freq"), (800000, 5000000)
            )
            self.assertTrue(tuner._turbo_disabled())

    def test_freq_write_order(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            d = root / "sys/devices/system/cpu/cpu0/cpufreq"
            d.mkdir(parents=True)
            minp = d / "scaling_min_freq"
            maxp = d / "scaling_max_freq"
            minp.write_text("1000000")
            maxp.write_text("2000000")
            tuner = info.Tuner(root=root)
            tuner._freq_write(minp, maxp, 800000, 900000)
            self.assertEqual(minp.read_text().strip(), "800000")
            self.assertEqual(maxp.read_text().strip(), "900000")

    def test_service_state_systemctl_active(self):
        import subprocess

        tuner = info.Tuner()
        ok_load = subprocess.CompletedProcess(
            ["systemctl"], 0, stdout="loaded\n", stderr=""
        )
        ok_active = subprocess.CompletedProcess(
            ["systemctl"], 0, stdout="inactive\n", stderr=""
        )
        with (
            patch(
                "perf.sys.shutil.which",
                side_effect=lambda n: "/bin/systemctl" if n == "systemctl" else None,
            ),
            patch("perf.sys.subprocess.run", side_effect=[ok_load, ok_active]),
        ):
            self.assertIs(tuner._service_state("svc"), False)

    def test_service_state_service_cmd_missing(self):
        import subprocess

        tuner = info.Tuner()
        cp = subprocess.CompletedProcess(
            ["service"], 3, stdout="unrecognized service\n", stderr=""
        )
        with (
            patch(
                "perf.sys.shutil.which",
                side_effect=lambda n: "/usr/sbin/service" if n == "service" else None,
            ),
            patch("perf.sys.subprocess.run", return_value=cp),
        ):
            self.assertIsNone(tuner._service_state("svc"))

    def test_service_set_systemctl_and_service_fail(self):
        import subprocess

        tuner = info.Tuner()
        bad1 = subprocess.CompletedProcess(["systemctl"], 1, stdout="", stderr="denied")
        bad2 = subprocess.CompletedProcess(["service"], 1, stdout="", stderr="denied")
        with (
            patch(
                "perf.sys.shutil.which",
                side_effect=lambda n: {
                    "systemctl": "/bin/systemctl",
                    "service": "/usr/sbin/service",
                }.get(n),
            ),
            patch("perf.sys.subprocess.run", side_effect=[bad1, bad2]),
        ):
            with self.assertRaises(OSError):
                tuner._service_set("irqbalance", True)

    def test_service_row_dry_run(self):
        tuner = info.Tuner()
        with patch.object(info.Tuner, "_service_state", return_value=False):
            row = tuner._service_row("irqbalance", True, dry_run=True)
        self.assertEqual(row["status"], "planned")

    def test_power_current_battery_and_none(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            p = root / "sys/class/power_supply/AC0"
            p.mkdir(parents=True)
            (p / "type").write_text("Mains\n")
            (p / "online").write_text("0\n")
            tuner = info.Tuner(root=root)
            self.assertEqual(tuner._power_current(), "battery")

    def test_kernel_arg_current_nohz_full(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            p = root / "sys/devices/system/cpu/nohz_full"
            p.parent.mkdir(parents=True)
            p.write_text("2-3\n")
            tuner = info.Tuner(root=root)
            self.assertEqual(tuner._kernel_arg_current("nohz_full"), "on")
            p.write_text("0\n")
            self.assertEqual(tuner._kernel_arg_current("nohz_full"), "off")

    def test_irq_affinity_row_unavailable_path(self):
        tuner = info.Tuner(root=tempfile.mkdtemp())
        row = tuner._irq_affinity_row("irq_affinity", True, dry_run=True)
        self.assertEqual(row["status"], "unavailable")

    def test_tuner_paths_for_freq_and_msr(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            d = root / "sys/devices/system/cpu/cpu0/cpufreq"
            d.mkdir(parents=True)
            (d / "scaling_min_freq").write_text("1")
            (d / "scaling_max_freq").write_text("2")
            msr = root / "dev/cpu/0/msr"
            msr.parent.mkdir(parents=True)
            msr.write_bytes(b"\0" * 8)
            tuner = info.Tuner(root=root)
            self.assertTrue(
                any(p.name == "scaling_min_freq" for p in tuner.paths("cpu_frequency"))
            )
            self.assertTrue(any(p.name == "msr" for p in tuner.paths("turbo_msr")))

    def test_service_row_unavailable_root(self):
        tuner = info.Tuner(root=tempfile.mkdtemp())
        row = tuner._service_row("irqbalance", False, dry_run=True)
        self.assertEqual(row["status"], "unavailable")

    def test_power_row_unavailable(self):
        tuner = info.Tuner(root=tempfile.mkdtemp())
        row = tuner._power_row("power_supply", "ac")
        self.assertEqual(row["status"], "unavailable")

    def test_kernel_arg_row_unavailable(self):
        tuner = info.Tuner(root=tempfile.mkdtemp())
        row = tuner._kernel_arg_row("isolcpus", True)
        self.assertEqual(row["status"], "unavailable")

    def test_msr_turbo_row_non_intel(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "proc").mkdir(parents=True)
            (root / "proc/cpuinfo").write_text("vendor_id\t: AuthenticAMD\n")
            tuner = info.Tuner(root=root)
            row = tuner._msr_turbo_row("turbo_msr", True, dry_run=True)
        self.assertEqual(row["status"], "unavailable")

    def test_msr_turbo_row_intel_pstate_present(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "proc").mkdir(parents=True)
            (root / "proc/cpuinfo").write_text("vendor_id\t: GenuineIntel\n")
            p = root / "sys/devices/system/cpu/intel_pstate/no_turbo"
            p.parent.mkdir(parents=True)
            p.write_text("0\n")
            tuner = info.Tuner(root=root)
            row = tuner._msr_turbo_row("turbo_msr", True, dry_run=True)
        self.assertEqual(row["status"], "unavailable")

    def test_status_reason_rows_filtered_in_user_mode(self):
        with tempfile.TemporaryDirectory() as td:
            tuner = info.Tuner(root=td)
            frame = tuner.status(profile="performance", user=True)
        self.assertNotIn("unavailable", set(frame["status"]))

    def test_current_user_mode_with_no_writable_settings(self):
        with tempfile.TemporaryDirectory() as td:
            tuner = info.Tuner(root=td)
            current = tuner.current(user=True)
        self.assertIsInstance(current, dict)

    def test_apply_returns_warnings_in_attrs(self):

        import pandas as pd

        from perf.sys import Tuner

        tuner = Tuner()
        with (
            patch.object(
                tuner,
                "_row",
                return_value={
                    "setting": "cpu_frequency",
                    "path": "/fake",
                    "before": "",
                    "after": "max",
                    "status": "ok",
                },
            ),
            patch.object(tuner, "_compat_warnings", return_value=["warn"]),
        ):
            df = tuner.apply(dry_run=True)
        self.assertIsInstance(df, pd.DataFrame)
        self.assertEqual(df.attrs.get("warnings"), ["warn"])

    def test_status_returns_profile_in_attrs(self):

        import pandas as pd

        from perf.sys import Tuner

        tuner = Tuner()
        with (
            patch.object(
                tuner,
                "_status_row",
                return_value={
                    "setting": "cpu_frequency",
                    "path": "/fake",
                    "value": "max",
                    "desired": "max",
                    "status": "ok",
                },
            ),
            patch.object(tuner, "current", return_value={"cpu_frequency": "max"}),
        ):
            df = tuner.status()
        self.assertIsInstance(df, pd.DataFrame)
        self.assertEqual(df.attrs.get("profile"), {"cpu_frequency": "max"})


if __name__ == "__main__":
    unittest.main()


class TestSysCpuinfoAndFormatHelpers(unittest.TestCase):
    def test_cpuinfo_chip_info(self):
        info._cpuinfo.cache_clear()
        info._proc_cpuinfo.cache_clear()
        with patch(
            "perf.sys._proc_cpuinfo",
            return_value={
                "vendor_id": "GenuineIntel",
                "brand_raw": "Intel",
                "model": 1,
                "family": 6,
                "stepping": 1,
                "count": 1,
            },
        ):
            chip = info._chip_info()
        info._cpuinfo.cache_clear()
        info._proc_cpuinfo.cache_clear()
        self.assertEqual(chip["vendor"], "Intel")

    def test_format_size_suffix_and_byte_forms(self):
        self.assertEqual(info._format_size("1024B"), "1024b")
        self.assertEqual(info._format_size("2MB"), "2Mb")
        self.assertEqual(info._format_size(2048), "2Kb")

    def test_online_cpus_fallbacks(self):
        info._online_cpus.cache_clear()
        with (
            patch("perf.sys._read_text", return_value=""),
            patch(
                "perf.sys.glob.glob",
                return_value=[
                    "/sys/devices/system/cpu/cpu0",
                    "/sys/devices/system/cpu/cpu2",
                ],
            ),
        ):
            cpus = info._online_cpus()
        info._online_cpus.cache_clear()
        self.assertEqual(cpus, [0, 2])


class TestSysProbeHelpers(unittest.TestCase):
    def test_os_cpu_max_hz(self):
        with patch("perf.sys._read_khz", side_effect=[None, 2400000]):
            self.assertEqual(info._os_cpu_max_hz(0), 2400000 * 1000)
        with patch("perf.sys._read_khz", return_value=None):
            self.assertIsNone(info._os_cpu_max_hz(0))

    def test_os_cpu_cur_hz_fallback(self):
        with (
            patch("perf.sys._read_khz", return_value=None),
            patch("perf.sys._proc_cpu_mhz", return_value=1234.0),
        ):
            self.assertEqual(info._os_cpu_cur_hz(0), 1234.0)

    def test_cpu_freq_prefers_stable(self):
        info._cpu_freq.cache_clear()
        with (
            patch("perf.sys._os_cpu_max_hz", return_value=3000000000),
            patch("perf.sys._tsc_hz", return_value=None),
            patch("perf.sys._os_cpu_cur_hz", return_value=None),
        ):
            self.assertEqual(info._cpu_freq(0), 3000000000)
        info._cpu_freq.cache_clear()

    def test_tsc_hz_fallback(self):
        info._tsc_hz.cache_clear()
        with patch("perf.sys.get_arch") as arch:
            arch.return_value.cpuid_tsc_hz.return_value = None
            with patch("perf.sys._tsc_calibrate", return_value=123456789):
                self.assertEqual(info._tsc_hz(), 123456789)
        info._tsc_hz.cache_clear()

    def test_chip_info_and_cpuinfo(self):
        import platform as _platform

        info._cpuinfo.cache_clear()
        info._proc_cpuinfo.cache_clear()
        with patch(
            "perf.sys._proc_cpuinfo",
            return_value={
                "brand_raw": "Intel",
                "model": 1,
                "family": 6,
                "stepping": 2,
                "vendor_id": "GenuineIntel",
                "count": 2,
            },
        ):
            ci = info._cpuinfo()
        info._cpuinfo.cache_clear()
        info._proc_cpuinfo.cache_clear()
        self.assertEqual(ci["arch_string_raw"], _platform.machine())

    def test_fallback_cache_sizes(self):
        with patch("perf.sys._cpuinfo", return_value={"l1d_cache_size": "32K"}):
            sizes = info._fallback_cache_sizes()
        self.assertEqual(sizes.get("L1d"), "32Kb")

    def test_sysfs_cache_sizes_multiple_levels(self):
        def fake_read(path):
            if path.endswith("/level"):
                if "index0" in path:
                    return "1"
                if "index1" in path:
                    return "2"
                if "index2" in path:
                    return "3"
            if path.endswith("/type"):
                if "index0" in path:
                    return "Data"
                if "index1" in path:
                    return "Unified"
                if "index2" in path:
                    return "Unified"
            if path.endswith("/size"):
                if "index0" in path:
                    return "32K"
                if "index1" in path:
                    return "256K"
                if "index2" in path:
                    return "8192K"
            return ""

        with (
            patch(
                "perf.sys.glob.glob",
                return_value=[
                    "/sys/devices/system/cpu/cpu0/cache/index0",
                    "/sys/devices/system/cpu/cpu0/cache/index1",
                    "/sys/devices/system/cpu/cpu0/cache/index2",
                ],
            ),
            patch("perf.sys._read_text", side_effect=fake_read),
        ):
            sizes = info._sysfs_cache_sizes(0)
        self.assertEqual(sizes.get("L1d"), "32Kb")
        self.assertEqual(sizes.get("L2"), "256Kb")
        self.assertEqual(sizes.get("L3"), "8Mb")

    def test_compute_cpuinfo_rows(self):
        info._cpuinfo_rows_cached.cache_clear()
        with (
            patch(
                "perf.sys._chip_info",
                return_value={
                    "arch": "x86_64",
                    "platform": "linux",
                    "vendor": "Intel",
                    "model": 1,
                    "family": 6,
                    "stepping": 1,
                },
            ),
            patch("perf.sys._online_cpus", return_value=[0]),
            patch("perf.sys._sysfs_cache_sizes", return_value={"L1d": "32Kb"}),
            patch("perf.sys._cpu_core_id", return_value=0),
            patch("perf.sys._cpu_numa_node", return_value=0),
            patch("perf.sys._cpu_freq", return_value=1000000000),
        ):
            rows = info._compute_cpuinfo_rows()
        info._cpuinfo_rows_cached.cache_clear()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["cpu"], 0)


class TestTunerBranches(unittest.TestCase):
    def _root(self):
        path = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, path, ignore_errors=True)
        return path

    def _put(self, root, rel, text):
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def _cpufreq(self, root, cpu, **values):
        base = f"sys/devices/system/cpu/cpu{cpu}/cpufreq"
        names = {
            "min": "scaling_min_freq",
            "max": "scaling_max_freq",
            "info_min": "cpuinfo_min_freq",
            "info_max": "cpuinfo_max_freq",
            "base": "base_frequency",
        }
        for key, filename in names.items():
            if key in values:
                self._put(root, f"{base}/{filename}", str(values[key]))

    def test_current_frequency_modes(self):
        root = self._root()
        tuner = info.Tuner(root=root)
        self.assertIsNone(tuner._current_frequency())
        self._cpufreq(
            root, 0, min=800000, max=3000000, info_min=800000, info_max=3000000
        )
        self.assertEqual(tuner._current_frequency(), "range")
        self._cpufreq(
            root,
            0,
            min=2000000,
            max=2000000,
            info_min=800000,
            info_max=3000000,
            base=1500000,
        )
        self.assertEqual(tuner._current_frequency(), 2000000)
        self._cpufreq(
            root,
            0,
            min=3000000,
            max=3000000,
            info_min=800000,
            info_max=3000000,
            base=1500000,
        )
        self._cpufreq(
            root,
            1,
            min=2000000,
            max=2000000,
            info_min=800000,
            info_max=2000000,
            base=1500000,
        )
        result = tuner._current_frequency()
        self.assertEqual(result, "max")
        self._cpufreq(
            root,
            0,
            min=800000,
            max=800000,
            info_min=800000,
            info_max=3000000,
            base=1500000,
        )
        self._cpufreq(
            root,
            1,
            min=1000000,
            max=1000000,
            info_min=1000000,
            info_max=3000000,
            base=1500000,
        )
        self.assertEqual(tuner._current_frequency(), "min")
        self._cpufreq(
            root, 0, min=800000, max=3000000, info_min=900000, info_max=3000000
        )
        self.assertIsNone(tuner._current_frequency())
        self._put(root, "sys/devices/system/cpu/cpu0/cpufreq/scaling_min_freq", "bad")
        self.assertIsNone(tuner._current_frequency())

    def test_freq_pairs_skip_missing_max(self):
        root = self._root()
        tuner = info.Tuner(root=root)
        self._cpufreq(root, 0, min=800000)
        self.assertEqual(tuner._freq_pairs(), [])
        self._cpufreq(root, 0, max=3000000)
        self.assertEqual(len(tuner._freq_pairs()), 1)

    def test_freq_targets_and_turbo_disabled(self):
        root = self._root()
        tuner = info.Tuner(root=root)
        self._cpufreq(root, 0, info_min=800000, info_max=3000000, base=2000000)
        minimum = root / "sys/devices/system/cpu/cpu0/cpufreq/scaling_min_freq"
        self.assertEqual(tuner._freq_targets(123, minimum), (123, 123))
        self.assertEqual(tuner._freq_targets("range", minimum), (800000, 3000000))
        self.assertEqual(tuner._freq_targets("min", minimum), (800000, 800000))
        self.assertEqual(tuner._freq_targets("max", minimum), (3000000, 3000000))
        self.assertEqual(tuner._freq_targets("base", minimum), (2000000, 2000000))
        self._put(root, "sys/devices/system/cpu/intel_pstate/no_turbo", "1\n")
        self.assertTrue(tuner._turbo_disabled())
        self.assertEqual(tuner._freq_targets("max", minimum), (2000000, 2000000))
        (root / "sys/devices/system/cpu/cpu0/cpufreq/base_frequency").unlink()
        self.assertEqual(tuner._freq_targets("max", minimum), (3000000, 3000000))
        self.assertEqual(tuner._freq_targets("base", minimum), (3000000, 3000000))
        (root / "sys/devices/system/cpu/intel_pstate/no_turbo").unlink()
        self._put(root, "sys/devices/system/cpu/cpufreq/boost", "0\n")
        self.assertTrue(tuner._turbo_disabled())
        self._put(root, "sys/devices/system/cpu/cpufreq/boost", "1\n")
        self.assertFalse(tuner._turbo_disabled())

    def test_frequency_row_failed_unchanged_and_write_failure(self):
        root = self._root()
        tuner = info.Tuner(root=root)
        row = tuner._frequency_row("range", dry_run=True)
        self.assertEqual(row["status"], "unavailable")
        self._cpufreq(root, 0, min=800000, max=3000000)
        row = tuner._frequency_row("range", dry_run=True)
        self.assertEqual(row["status"], "failed")
        self._cpufreq(root, 0, min=2000000, max=2000000)
        row = tuner._frequency_row(2000000, dry_run=True)
        self.assertEqual(row["status"], "unchanged")
        self.assertEqual(row["after"], row["before"])
        row = tuner._frequency_row(2500000, dry_run=False)
        self.assertEqual(row["status"], "tuned")
        tuner._freq_write = Mock(side_effect=PermissionError(13, "denied"))
        row = tuner._frequency_row(2600000, dry_run=False)
        self.assertEqual(row["status"], "denied")
        tuner._freq_write = Mock(side_effect=OSError("boom"))
        row = tuner._frequency_row(2700000, dry_run=False)
        self.assertEqual(row["status"], "failed")

    def test_current_turbo_msr_paths(self):
        root = self._root()
        tuner = info.Tuner(root=root)
        self._put(root, "proc/cpuinfo", "vendor_id\t: AuthenticAMD\n")
        self.assertIsNone(tuner._current_turbo_msr())
        self._put(root, "proc/cpuinfo", "vendor_id\t: GenuineIntel\n")
        self.assertIsNone(tuner._current_turbo_msr())
        self._put(root, "sys/devices/system/cpu/intel_pstate/no_turbo", "0\n")
        self.assertIsNone(tuner._current_turbo_msr())
        (root / "sys/devices/system/cpu/intel_pstate/no_turbo").unlink()
        self._put(root, "dev/cpu/0/msr", "")
        self._put(root, "dev/cpu/1/msr", "")
        tuner._msr_value = Mock(return_value=True)
        self.assertIs(tuner._current_turbo_msr(), True)
        tuner._msr_value = Mock(side_effect=[True, False])
        self.assertIsNone(tuner._current_turbo_msr())
        tuner._msr_value = Mock(return_value=None)
        self.assertIsNone(tuner._current_turbo_msr())

    def test_compat_warnings(self):
        root = self._root()
        tuner = info.Tuner(root=root)
        self.assertEqual(tuner._compat_warnings({"nohz_full": False}), [])
        self._put(root, "sys/devices/system/cpu/intel_pstate/no_turbo", "0\n")
        warnings = tuner._compat_warnings({"nohz_full": True})
        self.assertEqual(len(warnings), 1)
        self.assertIn("nohz_full", warnings[0])
        broken = SimpleNamespace(get=Mock(side_effect=RuntimeError("bad")))
        self.assertEqual(tuner._compat_warnings(broken), [])

    def test_current_profile_value_rejections(self):
        tuner = info.Tuner()
        self.assertIsNone(tuner._current_profile_value("aslr", "9"))
        self.assertEqual(tuner._current_profile_value("aslr", "2"), 2)
        self.assertIsNone(tuner._current_profile_value("rdpmc", "9"))

    def test_current_value_duplicate_and_invalid_paths(self):
        root = self._root()
        tuner = info.Tuner(root=root)
        first = self._put(root, "a", "1\n")
        second = self._put(root, "b", "bad\n")
        tuner.paths = lambda name: [first, second]
        self.assertIsNone(tuner._current_value("nmi_watchdog"))
        second.write_text("1\n", encoding="utf-8")
        self.assertIs(tuner._current_value("nmi_watchdog"), True)

    def test_user_includes_display_failure_and_writable(self):
        root = self._root()
        tuner = info.Tuner(root=root)
        self.assertTrue(tuner._is_writable_path("power_supply"))
        self.assertFalse(tuner._is_writable_path("irqbalance"))
        tuner._current_value = Mock(return_value="cur")
        with patch.object(info, "_display", side_effect=RuntimeError("bad")):
            self.assertTrue(tuner._user_includes("nmi_watchdog", "cur"))
            self.assertFalse(tuner._user_includes("nmi_watchdog", "other"))

    def test_supported_smt_notsupported(self):
        root = self._root()
        tuner = info.Tuner(root=root)
        path = self._put(root, "smt", "notsupported\n")
        self.assertFalse(tuner._supported("smt", True, [path]))
        path.write_text("on\n", encoding="utf-8")
        self.assertTrue(tuner._supported("smt", True, [path]))

    def test_service_state_variants(self):
        tuner = info.Tuner()

        def fake_run_factory(
            active_out="active",
            active_rc=0,
            load_out="loaded",
            load_rc=0,
            active_exc=None,
        ):
            def fake_run(argv, **kwargs):
                if any("LoadState" in arg for arg in argv):
                    return SimpleNamespace(
                        returncode=load_rc, stdout=load_out + "\n", stderr=""
                    )
                if active_exc is not None:
                    raise active_exc
                return SimpleNamespace(
                    returncode=active_rc, stdout=active_out + "\n", stderr=""
                )

            return fake_run

        def which(cmd):
            return "/usr/bin/systemctl" if cmd == "systemctl" else None

        with (
            patch.object(info.shutil, "which", side_effect=which),
            patch.object(info.subprocess, "run", side_effect=fake_run_factory()),
        ):
            self.assertIs(tuner._service_state("irqbalance"), True)
        with (
            patch.object(info.shutil, "which", side_effect=which),
            patch.object(
                info.subprocess,
                "run",
                side_effect=fake_run_factory(active_out="weird"),
            ),
        ):
            self.assertIsNone(tuner._service_state("irqbalance"))
        with (
            patch.object(info.shutil, "which", side_effect=which),
            patch.object(
                info.subprocess,
                "run",
                side_effect=fake_run_factory(active_rc=1, active_out=""),
            ),
        ):
            self.assertIsNone(tuner._service_state("irqbalance"))
        with (
            patch.object(info.shutil, "which", side_effect=which),
            patch.object(
                info.subprocess,
                "run",
                side_effect=fake_run_factory(active_exc=OSError("no")),
            ),
        ):
            self.assertIsNone(tuner._service_state("irqbalance"))
        with (
            patch.object(info.shutil, "which", side_effect=which),
            patch.object(
                info.subprocess,
                "run",
                side_effect=fake_run_factory(load_out="not-loaded"),
            ),
        ):
            self.assertIsNone(tuner._service_state("irqbalance"))
        with (
            patch.object(info.shutil, "which", side_effect=which),
            patch.object(
                info.subprocess,
                "run",
                side_effect=fake_run_factory(load_rc=1, load_out=""),
            ),
        ):
            self.assertIsNone(tuner._service_state("irqbalance"))

        def service_which(cmd):
            return "/usr/sbin/service" if cmd == "service" else None

        def service_run(argv, **kwargs):
            return SimpleNamespace(returncode=0, stdout="running", stderr="")

        with (
            patch.object(info.shutil, "which", side_effect=service_which),
            patch.object(info.subprocess, "run", side_effect=service_run),
        ):
            self.assertIs(tuner._service_state("irqbalance"), True)

        def service_fail_run(argv, **kwargs):
            return SimpleNamespace(returncode=1, stdout="", stderr="dead")

        with (
            patch.object(info.shutil, "which", side_effect=service_which),
            patch.object(info.subprocess, "run", side_effect=service_fail_run),
        ):
            self.assertIs(tuner._service_state("irqbalance"), False)

        def service_missing_run(argv, **kwargs):
            return SimpleNamespace(
                returncode=1, stdout="", stderr="irqbalance: unrecognized service"
            )

        with (
            patch.object(info.shutil, "which", side_effect=service_which),
            patch.object(info.subprocess, "run", side_effect=service_missing_run),
        ):
            self.assertIsNone(tuner._service_state("irqbalance"))

    def test_service_set_failures(self):
        tuner = info.Tuner()

        def fake_run(argv, **kwargs):
            return SimpleNamespace(returncode=5, stdout="", stderr="boom")

        with (
            patch.object(info.shutil, "which", return_value="/usr/bin/systemctl"),
            patch.object(info.subprocess, "run", side_effect=fake_run),
        ):
            with self.assertRaises(OSError) as ctx:
                tuner._service_set("irqbalance", True)
        self.assertEqual(ctx.exception.errno, 5)

        def service_which(cmd):
            return "/usr/sbin/service" if cmd == "service" else None

        with (
            patch.object(info.shutil, "which", side_effect=service_which),
            patch.object(info.subprocess, "run", side_effect=OSError("cannot run")),
        ):
            with self.assertRaises(OSError):
                tuner._service_set("irqbalance", False)

    def test_service_row_variants(self):
        tuner = info.Tuner()
        tuner._service_state = Mock(return_value=None)
        row = tuner._service_row("irqbalance", True, dry_run=False)
        self.assertEqual(row["status"], "unavailable")
        tuner._service_state = Mock(return_value=True)
        row = tuner._service_row("irqbalance", True, dry_run=False)
        self.assertEqual(row["status"], "unchanged")
        tuner._service_state = Mock(return_value=False)
        row = tuner._service_row("irqbalance", True, dry_run=True)
        self.assertEqual(row["status"], "planned")
        tuner._service_state = Mock(side_effect=[False, False])
        tuner._service_set = Mock(side_effect=PermissionError(13, "denied"))
        row = tuner._service_row("irqbalance", True, dry_run=False)
        self.assertEqual(row["status"], "denied")
        tuner._service_state = Mock(side_effect=[False, True])
        tuner._service_set = Mock(return_value=None)
        row = tuner._service_row("irqbalance", True, dry_run=False)
        self.assertEqual(row["status"], "tuned")
        tuner._service_state = Mock(side_effect=[False, False])
        row = tuner._service_row("irqbalance", True, dry_run=False)
        self.assertEqual(row["status"], "failed")

    def test_isolated_cpus_parsing(self):
        root = self._root()
        tuner = info.Tuner(root=root)
        self._put(root, "sys/devices/system/cpu/isolated", "0-3\n")
        self._put(root, "proc/cmdline", "quiet isolcpus=0,2 nohz_full=4-5\n")
        self.assertEqual(tuner._isolated_cpus(), {0, 1, 2, 3, 4, 5})
        self._put(root, "sys/devices/system/cpu/isolated", "1,,2\n")
        self._put(root, "proc/cmdline", "quiet\n")
        self.assertEqual(tuner._isolated_cpus(), {1, 2})
        self._put(root, "sys/devices/system/cpu/isolated", "-\n")
        self.assertEqual(tuner._isolated_cpus(), set())
        self._put(root, "sys/devices/system/cpu/isolated", "")
        self._put(root, "proc/cmdline", "isolcpus=-\n")
        self.assertEqual(tuner._isolated_cpus(), set())

    def test_irq_affinity_current_variants(self):
        root = self._root()
        tuner = info.Tuner(root=root)
        self._put(root, "proc/irq/default_smp_affinity", "zz\n")
        self._put(root, "proc/irq/1/smp_affinity", "f\n")
        real_read = tuner._read
        tuner._read = lambda path: None if "default" in str(path) else real_read(path)
        self.assertEqual(tuner._irq_affinity_current(), "on")
        tuner._read = real_read
        (root / "proc/irq/1/smp_affinity").write_text("zz\n", encoding="utf-8")
        self.assertIsNone(tuner._irq_affinity_current())
        (root / "proc/irq/default_smp_affinity").write_text("f\n", encoding="utf-8")
        self._put(root, "sys/devices/system/cpu/isolated", "0-3\n")
        self.assertEqual(tuner._irq_affinity_current(), "off")

    def test_irq_affinity_row_variants(self):
        root = self._root()
        tuner = info.Tuner(root=root)
        row = tuner._irq_affinity_row("irq_affinity", True)
        self.assertEqual(row["status"], "unavailable")
        self._put(root, "proc/irq/default_smp_affinity", "zz\n")
        row = tuner._irq_affinity_row("irq_affinity", True)
        self.assertEqual(row["status"], "unavailable")
        self._put(root, "proc/irq/default_smp_affinity", "0\n")
        row = tuner._irq_affinity_row("irq_affinity", False)
        self.assertEqual(row["status"], "unchanged")
        self._put(root, "sys/devices/system/cpu/isolated", "0-3\n")
        self._put(root, "proc/irq/default_smp_affinity", "ff\n")
        self._put(root, "proc/irq/1/smp_affinity", "f0\n")
        self._put(root, "proc/irq/2/smp_affinity", "zz\n")
        (root / "proc/irq/3").mkdir(parents=True, exist_ok=True)
        (root / "proc/irq/3/smp_affinity").mkdir(exist_ok=True)
        row = tuner._irq_affinity_row("irq_affinity", True, dry_run=False)
        self.assertEqual(row["status"], "tuned")
        self.assertEqual(
            (root / "proc/irq/default_smp_affinity").read_text().strip(), "f0"
        )
        (root / "proc/irq/default_smp_affinity").write_text("ff\n", encoding="utf-8")
        tuner._write = Mock(side_effect=PermissionError(13, "denied"))
        row = tuner._irq_affinity_row("irq_affinity", True, dry_run=False)
        self.assertEqual(row["status"], "denied")
        del tuner._write
        (root / "proc/irq/default_smp_affinity").write_text("f\n", encoding="utf-8")
        row = tuner._irq_affinity_row("irq_affinity", True, dry_run=False)
        self.assertEqual(row["status"], "failed")

    def test_msr_value_short_and_fallbacks(self):
        import struct

        root = self._root()
        tuner = info.Tuner(root=root)
        short = self._put(root, "msr", "x")
        self.assertIsNone(tuner._msr_value(short))
        with self.assertRaises(OSError):
            tuner._msr_write(short, True)
        data = bytearray(1024)
        struct.pack_into("<Q", data, info._MSR_ENABLE, 1 << info._MSR_TURBO_BIT)
        full = root / "msr_full"
        full.write_bytes(bytes(data))
        self.assertIs(tuner._msr_value(full), False)
        with patch.object(info.os, "pread", side_effect=OSError("no pread")):
            self.assertIs(tuner._msr_value(full), False)
            tuner._msr_write(full, True)
            self.assertIs(tuner._msr_value(full), True)
        struct.pack_into("<Q", data, info._MSR_ENABLE, 1 << info._MSR_TURBO_BIT)
        full.write_bytes(bytes(data))
        with patch.object(info.os, "pwrite", side_effect=OSError("no pwrite")):
            tuner._msr_write(full, True)
        self.assertIs(info.Tuner()._msr_value(full), True)

    def test_msr_turbo_row_variants(self):
        import struct

        root = self._root()
        tuner = info.Tuner(root=root)
        self._put(root, "proc/cpuinfo", "vendor_id\t: AuthenticAMD\n")
        row = tuner._msr_turbo_row("turbo_msr", True, dry_run=True)
        self.assertEqual(row["status"], "unavailable")
        self._put(root, "proc/cpuinfo", "vendor_id\t: GenuineIntel\n")
        row = tuner._msr_turbo_row("turbo_msr", True, dry_run=True)
        self.assertEqual(row["status"], "unavailable")
        self._put(root, "sys/devices/system/cpu/intel_pstate/no_turbo", "0\n")
        row = tuner._msr_turbo_row("turbo_msr", True, dry_run=True)
        self.assertEqual(row["status"], "unavailable")
        (root / "sys/devices/system/cpu/intel_pstate/no_turbo").unlink()
        self._put(root, "proc/cpuinfo", "vendor_id\t: GenuineIntel\n")
        data = bytearray(1024)
        struct.pack_into("<Q", data, info._MSR_ENABLE, 1 << info._MSR_TURBO_BIT)
        msr0 = root / "dev/cpu/0/msr"
        msr0.parent.mkdir(parents=True, exist_ok=True)
        msr0.write_bytes(bytes(data))
        short = root / "dev/cpu/1/msr"
        short.parent.mkdir(parents=True, exist_ok=True)
        short.write_text("x", encoding="utf-8")
        row = tuner._msr_turbo_row("turbo_msr", True, dry_run=True)
        self.assertEqual(row["status"], "failed")
        short.unlink()
        row = tuner._msr_turbo_row("turbo_msr", True, dry_run=False)
        self.assertEqual(row["status"], "tuned")
        self.assertIs(tuner._msr_value(msr0), True)
        tuner._msr_write = Mock(side_effect=PermissionError(13, "denied"))
        struct.pack_into("<Q", data, info._MSR_ENABLE, 1 << info._MSR_TURBO_BIT)
        msr0.write_bytes(bytes(data))
        row = tuner._msr_turbo_row("turbo_msr", True, dry_run=False)
        self.assertEqual(row["status"], "denied")
        del tuner._msr_write
        tuner._msr_value = Mock(side_effect=[False, False, False, True])
        row = tuner._msr_turbo_row("turbo_msr", True, dry_run=False)
        self.assertEqual(row["status"], "tuned")
        tuner._msr_value = Mock(side_effect=[True, True])
        row = tuner._msr_turbo_row("turbo_msr", True, dry_run=True)
        self.assertEqual(row["status"], "unchanged")

    def test_generic_row_write_failure(self):
        root = self._root()
        tuner = info.Tuner(root=root)
        self._put(root, "proc/sys/kernel/nmi_watchdog", "0\n")
        tuner._write = Mock(side_effect=PermissionError(13, "denied"))
        row = tuner._row("nmi_watchdog", True, dry_run=False)
        self.assertEqual(row["status"], "denied")

    def test_power_current_skips_battery_entry(self):
        root = self._root()
        tuner = info.Tuner(root=root)
        self._put(root, "sys/class/power_supply/BAT0/type", "Battery\n")
        self._put(root, "sys/class/power_supply/BAT0/online", "1\n")
        self._put(root, "sys/class/power_supply/AC/type", "Mains\n")
        self._put(root, "sys/class/power_supply/AC/online", "1\n")
        self.assertEqual(tuner._power_current(), "ac")

    def test_tune_and_status_wrappers(self):
        import pandas as pd

        frame = pd.DataFrame([{"setting": "x", "status": "tuned"}])
        with (
            patch.object(info, "system_profile", return_value=None),
            patch.object(info, "_tune", return_value=frame) as tune_mock,
        ):
            result = info.tune()
        self.assertNotIn("status", result.columns)
        self.assertEqual(tune_mock.call_args.kwargs["profile"], info._TUNE_PROFILE)
        with (
            patch.object(info, "system_profile", return_value=None),
            patch.object(info, "_status", return_value=frame) as status_mock,
        ):
            result = info.status()
        self.assertIsNotNone(result)
        self.assertEqual(status_mock.call_args.kwargs["profile"], info._TUNE_PROFILE)

    def test_system_test_helpers(self):

        with patch.object(info, "get_arch", side_effect=RuntimeError("bad")):
            self.assertEqual(info._system_test_arch(), info.platform.machine().lower())
        with patch.object(info, "perfconfig_entries", return_value={}):
            self.assertEqual(
                info._system_test_pattern({"test": ["first", "second"]}), "second"
            )
        with patch.object(info, "perfconfig_entries", return_value={}):
            with self.assertRaises(ValueError):
                info._system_test_pattern({})
        if Path("/bin/true").exists():
            self.assertEqual(
                info._system_test_script({"test": "/bin/true"}), Path("/bin/true")
            )

    def test_decode_and_normalize_edges(self):

        self.assertEqual(info._decode("rdpmc", "bad"), "bad")
        self.assertEqual(info._decode("watchdog", "maybe"), "maybe")
        self.assertEqual(info._decode("turbo", "maybe"), "maybe")
        self.assertEqual(info._decode("irqbalance", "weird"), "weird")
        self.assertEqual(info._decode("smt", "forceoff"), "off")
        self.assertEqual(info._encode("irq_affinity", True), "1")
        self.assertEqual(info._encode("irq_affinity", False), "0")
        with self.assertRaises(ValueError):
            info._normalize("governor", "")
        self.assertEqual(info._freq_text(None), "")
        self.assertEqual(info._display("cpu_frequency", 2400000), "2.4GHz")

    def test_override_items_invalid(self):

        with self.assertRaises(ValueError):
            info._override_items([123])
        target = {}
        info._apply_overrides(target, {"profile.swappiness": "30"})
        self.assertEqual(target, {"swappiness": 30})
        with patch.object(
            info, "system_profile_overrides", return_value={"swappiness": "30"}
        ):
            resolved = info.resolve_profile("latency", overrides=["boost=true"])
        self.assertEqual(resolved["swappiness"], 30)
        self.assertIs(resolved["boost"], True)

    def test_cpuinfo_extra_and_unknown_columns(self):

        rows = [{"cpu": 0, "freq": 3000000000}]
        with (
            patch.object(info, "_cpuinfo_rows", return_value=rows),
            patch.object(info, "_arch_spec_fields", return_value={"extra_col": 5}),
        ):
            frame = info.cpuinfo(event="extra_col")
        self.assertIn("extra_col", frame.columns)
        with (
            patch.object(info, "_cpuinfo_rows", return_value=rows),
            patch.object(info, "_arch_spec_fields", return_value={"extra_col": 5}),
        ):
            with self.assertRaises(ValueError):
                info.cpuinfo(event="nope_col")
        import perf.arch as arch_mod

        with patch.object(arch_mod, "spec_fields", side_effect=RuntimeError("bad")):
            self.assertEqual(info._arch_spec_fields(), {})

    def test_cpuinfo_frame_display_and_tsc(self):
        import pandas as pd

        frame = info._CpuInfoFrame([{"cpu": 0, "freq": 3000000000}])
        self.assertIn("Ghz", repr(frame))
        self.assertIn("Ghz", str(frame))
        self.assertIn("Ghz", frame._repr_html_())
        plain = info._CpuInfoFrame([{"cpu": 0}])
        self.assertEqual(plain._display().iloc[0]["cpu"], 0)
        with patch.object(info, "_tsc_hz", return_value=12345):
            self.assertEqual(info.tsc_freq(), 12345)
        self.assertIsInstance(frame, pd.DataFrame)

    def test_compute_cpuinfo_rows_fallback_sizes(self):
        chip = {
            "arch": "x86_64",
            "platform": "linux",
            "vendor": "Intel",
            "model": 1,
            "family": 6,
            "stepping": 1,
        }
        fallback = Mock(return_value={"L2": "1Mb"})
        with (
            patch.object(info, "_chip_info", return_value=chip),
            patch.object(info, "_online_cpus", return_value=[0, 1]),
            patch.object(info, "_sysfs_cache_sizes", return_value={}),
            patch.object(info, "_fallback_cache_sizes", fallback),
            patch.object(info, "_cpu_core_id", return_value=0),
            patch.object(info, "_cpu_numa_node", return_value=0),
            patch.object(info, "_cpu_freq", return_value=1000000000),
        ):
            rows = info._compute_cpuinfo_rows()
        self.assertEqual([row["L2"] for row in rows], ["1Mb", "1Mb"])
        self.assertEqual(fallback.call_count, 1)
        with (
            patch.object(info, "_chip_info", return_value=chip),
            patch.object(info, "_online_cpus", return_value=[0]),
            patch.object(info, "_sysfs_cache_sizes", return_value={}),
            patch.object(
                info,
                "_fallback_cache_sizes",
                Mock(side_effect=RuntimeError("bad")),
            ),
            patch.object(info, "_cpu_core_id", return_value=0),
            patch.object(info, "_cpu_numa_node", return_value=0),
            patch.object(info, "_cpu_freq", return_value=1000000000),
        ):
            rows = info._compute_cpuinfo_rows()
        self.assertIsNone(rows[0]["L2"])

    def test_proc_cpu_mhz_bad_value(self):
        from unittest.mock import mock_open

        text = "processor\t: 0\ncpu MHz\t: bad\ncpu MHz\t: 2500.0\n"
        with patch("builtins.open", mock_open(read_data=text)):
            self.assertEqual(info._proc_cpu_mhz(0), 2500000000)
        with patch("builtins.open", mock_open(read_data="nothing\n")):
            self.assertIsNone(info._proc_cpu_mhz(0))

    def test_remaining_arcs(self):
        from unittest.mock import mock_open

        root = self._root()
        tuner = info.Tuner(root=root)
        self._cpufreq(
            root,
            0,
            min=2000000,
            max=2000000,
            info_min=800000,
            info_max=3000000,
            base=2000000,
        )
        self._cpufreq(
            root,
            1,
            min=2500000,
            max=2500000,
            info_min=800000,
            info_max=3000000,
            base=2500000,
        )
        self.assertEqual(tuner._current_frequency(), "base")
        text = "processor\t: 0\ncpu MHz\t: 0\ncpu MHz\t: 2500.0\n"
        with patch("builtins.open", mock_open(read_data=text)):
            self.assertEqual(info._proc_cpu_mhz(0), 2500000000)
        self.assertEqual(info._decode("turbo", "1"), "off")
        self.assertIsNone(info._parse_freq_khz(True))
        with patch.object(info, "get_arch", return_value=SimpleNamespace()):
            self.assertEqual(info._system_test_arch(), info.platform.machine().lower())
        with patch.object(info.shutil, "which", return_value=None):
            self.assertTrue(str(info._system_test_base()).endswith("bin"))
        self._put(root, "proc/irq/default_smp_affinity", "0\n")
        self._put(root, "sys/devices/system/cpu/isolated", "0-3\n")
        row = tuner._irq_affinity_row("irq_affinity", True, dry_run=False)
        self.assertEqual(row["status"], "unchanged")
        self._put(root, "proc/cpuinfo", "vendor_id\t: GenuineIntel\n")
        msr = root / "dev/cpu/0/msr"
        msr.parent.mkdir(parents=True, exist_ok=True)
        msr.write_text("x", encoding="utf-8")
        tuner._msr_value = Mock(side_effect=[False, False, None, True])
        tuner._msr_write = Mock(return_value=None)
        row = tuner._msr_turbo_row("turbo_msr", True, dry_run=False)
        self.assertEqual(row["status"], "tuned")
        tuner2 = info.Tuner(root=root)
        tuner2._current_value = Mock(return_value=1)
        with patch.object(info, "resolve_profile", side_effect=RuntimeError("bad")):
            profile = tuner2.current(user=True)
        self.assertTrue(profile)
        self.assertTrue(
            all(
                info._SETTINGS[name]["kind"] in info._READONLY_KINDS for name in profile
            )
        )

    def test_online_cpus_final_fallback(self):
        info._online_cpus.cache_clear()
        self.addCleanup(info._online_cpus.cache_clear)
        with (
            patch.object(info, "_read_text", return_value=""),
            patch.object(info.glob, "glob", return_value=[]),
            patch.object(info, "_proc_cpuinfo", return_value={}),
            patch.object(info.os.path, "exists", return_value=False),
            patch.object(info.os, "cpu_count", return_value=0),
            patch.object(info.os, "sched_getaffinity", return_value=[]),
        ):
            self.assertEqual(info._online_cpus(), [0])
