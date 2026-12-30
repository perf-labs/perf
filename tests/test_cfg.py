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
# OUT OF OR IN CONNECTION WITH THE WARRANTIES OF MERCHANTABILITY,
# FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
# AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
# LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
# OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
# SOFTWARE.

# pylint: disable=reimported,protected-access,too-few-public-methods,unused-argument

import argparse
import io
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, mock_open, patch

from perf import cfg


def _write_file(case, text, suffix=".ini"):
    handle = tempfile.NamedTemporaryFile(
        "w", suffix=suffix, delete=False, encoding="utf-8"
    )
    with handle:
        handle.write(text)
    case.addCleanup(lambda: Path(handle.name).unlink(missing_ok=True))
    return handle.name


def _parser():
    parser = argparse.ArgumentParser(prog="perf-benchmark")
    parser.add_argument("target", nargs="*")
    parser.add_argument("-e", "--event", default=None)
    parser.add_argument("--samples", default=None)
    parser.add_argument("--flag", action="store_true")
    parser.add_argument("--opt", nargs="?", const="yes", default=None)
    parser.add_argument("--sort-by", dest="sort_by", default=None)
    return parser


class TestScalarGetters(unittest.TestCase):
    def test_resamples_and_permutations_fall_back(self):

        with patch.object(cfg, "perfconfig_scalar", return_value="12"):
            self.assertEqual(cfg.resamples_value("bad"), 12)
            self.assertEqual(cfg.resamples_value(None), 12)
        with patch.object(cfg, "perfconfig_scalar", return_value="7"):
            self.assertEqual(cfg.permutations_value("bad"), 7)
        self.assertEqual(cfg.resamples_value("3"), 3)
        self.assertEqual(cfg.permutations_value(4), 4)

    def test_system_profile_variants(self):

        def profile(raw):
            with patch.object(cfg, "perfconfig_entries", return_value={"profile": raw}):
                return cfg.system_profile()

        self.assertEqual(profile(["a", "b"]), "b")
        self.assertIsNone(profile([]))
        self.assertIsNone(profile(None))
        self.assertEqual(profile("skylake"), "skylake")
        self.assertEqual(profile("{baditem}"), "{baditem}")
        self.assertEqual(profile("[1, 2]"), "[1, 2]")

    def test_system_profile_overrides(self):

        entries = {
            "profile.aslr": "off",
            "profile.": "ignored",
            "other": "ignored",
            "profile.count": ["1", "2"],
            "profile.ratio": "1.5",
            "profile.bad": "{baditem}",
            "profile.num": 3,
            "profile.empty": [],
        }
        with patch.object(cfg, "perfconfig_entries", return_value=entries):
            out = cfg.system_profile_overrides()
        self.assertEqual(
            out,
            {
                "aslr": "off",
                "count": 2,
                "ratio": 1.5,
                "bad": "{baditem}",
                "num": 3,
                "empty": [],
            },
        )

    def test_groupby_and_config_columns(self):

        with patch.object(cfg, "perfconfig_value", return_value=["a", "b"]):
            self.assertEqual(cfg.groupby_default(), ["a", "b"])
        with patch.object(cfg, "perfconfig_value", return_value="cycles,ipc"):
            self.assertEqual(cfg.groupby_default(), ["cycles", "ipc"])
        with patch.object(cfg, "perfconfig_value", return_value=None):
            self.assertEqual(cfg.groupby_default(), [])
        with patch.object(
            cfg, "perfconfig_aliases", return_value={"config": "a, b,,c"}
        ):
            self.assertEqual(cfg.config_columns(), ["a", "b", "c"])
        with patch.object(cfg, "perfconfig_aliases", return_value={}):
            self.assertEqual(cfg.config_columns(), [])

    def test_section_value_and_perfconfig_value_branches(self):

        self.assertEqual(cfg._section_value({"a": {"b": 1}}, "a.b"), 1)
        self.assertEqual(cfg._section_value({"a": 1}, "a.b", "dflt"), "dflt")
        self.assertEqual(cfg._section_value(5, "a", "dflt"), "dflt")
        with patch.object(cfg, "perfconfig_section", return_value={"a": {"b": [1]}}):
            self.assertEqual(cfg.perfconfig_value("s", "a.b"), [1])
            self.assertEqual(cfg.perfconfig_value("s", "a"), {"b": [1]})
        self.assertEqual(cfg._perfconfig_value(None), "")
        self.assertEqual(cfg._perfconfig_value(["a", "b"]), "a\nb")
        self.assertEqual(cfg._perfconfig_value(" x "), "x")

    def test_perfconfig_list_and_scalar_shapes(self):

        with patch.object(cfg, "perfconfig_value", return_value=None):
            self.assertEqual(cfg.perfconfig_list("s", "k", default=["d"]), ["d"])
            self.assertEqual(cfg.perfconfig_list("s", "k"), [])
            self.assertIsNone(cfg.perfconfig_scalar("s", "k"))
            self.assertEqual(cfg.perfconfig_scalar("s", "k", default="d"), "d")
        with patch.object(cfg, "perfconfig_value", return_value=["1", 2]):
            self.assertEqual(cfg.perfconfig_list("s", "k"), ["1", "2"])
            self.assertEqual(cfg.perfconfig_scalar("s", "k"), 2)
        with patch.object(cfg, "perfconfig_value", return_value=[]):
            self.assertEqual(cfg.perfconfig_scalar("s", "k", default="d"), "d")
        with patch.object(cfg, "perfconfig_value", return_value="a,b"):
            self.assertEqual(cfg.perfconfig_list("s", "k"), ["a", "b"])
        with patch.object(cfg, "perfconfig_value", return_value=""):
            self.assertEqual(cfg.perfconfig_list("s", "k", default=["d"]), ["d"])
        with patch.object(cfg, "perfconfig_value", return_value=5):
            self.assertEqual(cfg.perfconfig_list("s", "k"), [5])
            self.assertEqual(cfg.event_defaults(), [5])

    def test_event_defaults_shapes(self):

        with patch.object(cfg, "perfconfig_value", return_value=None):
            self.assertEqual(cfg.event_defaults(), [])
        with patch.object(cfg, "perfconfig_value", return_value=["a", 1]):
            self.assertEqual(cfg.event_defaults(), ["a", "1"])
        with patch.object(cfg, "perfconfig_value", return_value="a,b"):
            self.assertEqual(cfg.event_defaults(), ["a", "b"])

    def test_explore_value_coercion(self):

        def explore(**kw):
            return {"backend": {"explore": kw}}

        self.assertEqual(cfg.explore_int_value(explore(steps="0x10"), "steps", 3), 16)
        self.assertEqual(cfg.explore_int_value(explore(steps=True), "steps", "4"), 4)
        self.assertEqual(cfg.explore_int_value(explore(steps=-1), "steps", 5), 5)
        self.assertEqual(cfg.explore_int_value(explore(steps="bad"), "steps", 6), 6)
        self.assertEqual(
            cfg.explore_float_value(explore(time_budget="2.5"), "time_budget", 1.0),
            2.5,
        )
        self.assertEqual(
            cfg.explore_float_value(explore(time_budget=True), "time_budget", "1.5"),
            1.5,
        )
        self.assertEqual(
            cfg.explore_float_value(explore(time_budget="nan"), "time_budget", 2.0),
            2.0,
        )
        self.assertEqual(
            cfg.explore_float_value(explore(time_budget=-1), "time_budget", 3.0),
            3.0,
        )
        with patch.object(cfg, "_explore_defaults", return_value={}):
            with self.assertRaises(ValueError):
                cfg.explore_default("steps")

    def test_explore_limits_propagate_and_fallback(self):

        getters = [
            (cfg.explore_steps, "explore_int_value", "explore_default", "steps"),
            (
                cfg.explore_states_limit,
                "explore_int_value",
                "explore_default",
                "states",
            ),
            (
                cfg.explore_branches_limit,
                "explore_int_value",
                "explore_default",
                "branches",
            ),
            (
                cfg.explore_time_budget_value,
                "explore_float_value",
                "explore_default",
                "time_budget",
            ),
        ]
        for getter, int_name, default_name, _key in getters:
            with self.subTest(getter=getter.__name__):
                with (
                    patch.object(cfg, default_name, return_value=3),
                    patch.object(cfg, int_name, side_effect=ValueError("bad")),
                ):
                    with self.assertRaises(ValueError):
                        getter()
                with (
                    patch.object(cfg, default_name, return_value=3),
                    patch.object(cfg, int_name, side_effect=RuntimeError("bad")),
                ):
                    self.assertEqual(getter(), 3)

    def test_benchmark_entry_cached_shapes(self):

        with patch.object(
            cfg, "_perfconfig_section_cached", return_value={"stack": [{"size": 5}]}
        ):
            self.assertEqual(cfg._benchmark_entry_cached("stack", ("a",)), {"size": 5})
        with patch.object(cfg, "_perfconfig_section_cached", return_value={"stack": 5}):
            self.assertEqual(cfg._benchmark_entry_cached("stack", ("b",)), {})
        with patch.object(
            cfg, "_perfconfig_section_cached", return_value={"stack": []}
        ):
            self.assertEqual(cfg._benchmark_entry_cached("stack", ("c",)), {})

    def test_plot_config_merges(self):

        section = {
            "type": "x",
            "group-by": "y",
            "event": "cycles",
            "sort-by": "z",
            "backend": "svg",
            "custom": 1,
        }
        with patch.object(cfg, "perfconfig_section", return_value=section):
            base = cfg.plot_config()
            self.assertEqual(base["backend"], "svg")
            self.assertNotIn("type", base)
            merged = cfg.plot_config({"backend": "png"})
            self.assertEqual(merged["backend"], "png")
            merged_ns = cfg.plot_config(SimpleNamespaceShim())
            self.assertIn("backend", merged_ns)


class SimpleNamespaceShim:
    backend = "pdf"


class TestApplyPerfconfig(unittest.TestCase):
    def test_missing_file_and_no_override_files(self):

        parser = _parser()
        argv = ["prog"]
        self.assertEqual(
            cfg.apply_perfconfig(parser, argv, "benchmark", config_path="/nope/x.ini"),
            argv,
        )
        with (
            patch.object(cfg, "_installed_perfconfig_path", return_value=None),
            patch.object(cfg, "_override_perfconfig_files", return_value=[]),
        ):
            self.assertEqual(cfg.apply_perfconfig(parser, argv, "benchmark"), argv)

    def test_override_files_skip_installed(self):

        path = _write_file(self, "[benchmark]\nevent = cycles\n")
        parser = _parser()
        with (
            patch.object(cfg, "_installed_perfconfig_path", return_value=path),
            patch.object(cfg, "_override_perfconfig_files", return_value=[Path(path)]),
        ):
            self.assertEqual(
                cfg.apply_perfconfig(parser, ["prog"], "benchmark"), ["prog"]
            )
        with (
            patch.object(cfg, "_installed_perfconfig_path", return_value=None),
            patch.object(cfg, "_override_perfconfig_files", return_value=[Path(path)]),
        ):
            out = cfg.apply_perfconfig(parser, ["prog"], "benchmark")
            self.assertIn("--event=cycles", out)

    def test_pending_values_flags_and_tail(self):

        path = _write_file(
            self,
            "@core = cycles,instructions\n"
            "[benchmark]\n"
            "event = @core\n"
            "samples = [1, 2]\n"
            "flag = true\n"
            "opt = 3\n"
            "unknownkey = x\n",
        )
        out = cfg.apply_perfconfig(_parser(), ["prog"], "benchmark", config_path=path)
        self.assertIn("--event=cycles,instructions", out)
        self.assertIn("--samples=1,2", out)
        self.assertIn("--flag", out)
        self.assertIn("--opt=3", out[-3:])
        self.assertNotIn("unknownkey", " ".join(out))

    def test_skip_callback_and_given_event(self):

        path = _write_file(self, "[benchmark]\nevent = cycles\nsamples = 2\n")
        out = cfg.apply_perfconfig(
            _parser(),
            ["prog"],
            "benchmark",
            config_path=path,
            skip=lambda key, value, command, given: key == "event",
        )
        self.assertNotIn("--event=cycles", out)
        self.assertIn("--samples=2", out)
        out = cfg.apply_perfconfig(_parser(), ["--list"], "benchmark", config_path=path)
        self.assertNotIn("--event=cycles", out)
        out = cfg.apply_perfconfig(
            _parser(), ["-e", "ipc"], "benchmark", config_path=path
        )
        self.assertNotIn("--event=cycles", out)

    def test_optional_value_variants_and_tail_before_separator(self):

        parser = _parser()
        for text, expected in (
            ("opt = false\n", None),
            ("opt = true\n", "--opt"),
            ("opt = 3\n", "--opt=3"),
        ):
            path = _write_file(self, "[benchmark]\n" + text)
            out = cfg.apply_perfconfig(
                parser, ["prog", "--", "rest"], "benchmark", config_path=path
            )
            if expected is None:
                self.assertNotIn("--opt", out)
            else:
                self.assertLess(out.index(expected), out.index("--"))

    def test_flag_values_and_invalid(self):

        parser = _parser()
        path = _write_file(self, "[benchmark]\nflag = false\n")
        out = cfg.apply_perfconfig(parser, ["prog"], "benchmark", config_path=path)
        self.assertNotIn("--flag", out)
        path = _write_file(self, "[benchmark]\nflag = maybe\n")
        with self.assertRaises(SystemExit):
            cfg.apply_perfconfig(parser, ["prog"], "benchmark", config_path=path)

    def test_prepend_and_native_list_fallback(self):

        path = _write_file(self, "[benchmark]\nsamples = [{baditem}]\n")
        out = cfg.apply_perfconfig(
            _parser(),
            ["prog", "rest"],
            "benchmark",
            config_path=path,
            prepend=True,
        )
        self.assertEqual(out[0], "prog")
        self.assertTrue(any(item.startswith("--samples=") for item in out[1:]))
        path = _write_file(self, "[benchmark]\nsamples = 4\n")
        out = cfg.apply_perfconfig(
            _parser(), [], "benchmark", config_path=path, prepend=True
        )
        self.assertEqual(out, ["--samples=4"])


class TestExpandConfigArgs(unittest.TestCase):
    def test_rewrites_and_passthroughs(self):

        parser = _parser()
        argv = ["--dcache.L1=hot", "x"]
        out = cfg.expand_config_args(parser, argv)
        self.assertEqual(out, argv)
        self.assertIsNot(out, argv)
        out = cfg.expand_config_args(
            parser,
            ["--mode", "fast", "--mode=slow", "--samples=3", "--foo.bar=1", 5, "--=x"],
            dotted_keys=("dcache",),
            value_keys=("mode",),
        )
        self.assertEqual(
            out,
            [
                "--config.mode=fast",
                "--config.mode=slow",
                "--samples=3",
                "--config.foo.bar=1",
                5,
                "--=x",
            ],
        )
        out = cfg.expand_config_args(parser, ["--", "--dcache.L1=hot"], ("dcache",))
        self.assertEqual(out, ["--", "--dcache.L1=hot"])
        out = cfg.expand_config_args(
            parser, ["--mode", "--samples=3"], ("dcache",), ("mode",)
        )
        self.assertEqual(out, ["--mode", "--samples=3"])
        out = cfg.expand_config_args(parser, ["--dcache[0x1]=hot"], ("dcache",))
        self.assertEqual(out, ["--dcache[0x1]=hot"])


class TestConfigFileLoading(unittest.TestCase):
    def test_load_none_stdin_inline_and_missing(self):

        self.assertEqual(cfg.load_config_file(None), {})
        with patch.object(cfg.sys, "stdin", io.StringIO('{"a": 1}')):
            self.assertEqual(cfg.load_config_file("-"), {"a": 1})
        self.assertEqual(cfg.load_config_file('{"a": 2}'), {"a": 2})
        with self.assertRaises(ValueError):
            cfg.load_config_file('{"a":')
        with self.assertRaises(ValueError):
            cfg.load_config_file("[1, 2]")
        with self.assertRaises(ValueError):
            cfg.load_config_file("/does/not/exist.ini")
        path = _write_file(self, "[benchmark]\nevent = cycles\n")
        with patch.object(cfg, "_perfconfig_stamp", return_value=None):
            with self.assertRaises(ValueError):
                cfg.load_config_file(path)

    def test_load_ini_sections(self):

        path = _write_file(
            self,
            "[benchmark]\nevent = cycles\nsamples = 3\n[analyze]\nevent = ipc\n",
        )
        self.assertEqual(
            cfg.load_config_file(path, "benchmark"),
            {"event": "cycles", "samples": 3},
        )
        with self.assertRaises(ValueError):
            cfg.load_config_file(path)
        with self.assertRaises(ValueError):
            cfg.load_config_file(path, "missing")
        with self.assertRaises(ValueError):
            cfg.load_config_file(path, "")
        empty = _write_file(self, "# only a comment\n")
        self.assertEqual(cfg.load_config_file(empty), {})
        single = _write_file(self, "[benchmark]\nevent = cycles\n")
        self.assertEqual(cfg.load_config_file(single), {"event": "cycles"})
        self.assertEqual(cfg.load_config_file(single, ini_omit=("event",)), {})

    def test_load_invalid_json_file(self):

        path = _write_file(self, "{bad", suffix=".json")
        with self.assertRaises(ValueError):
            cfg.load_config_file(path)

    def test_parse_config_text_variants(self):

        self.assertEqual(cfg._parse_config_text('{"a": 1}', "x", True), {"a": 1})
        with self.assertRaises(ValueError):
            cfg._parse_config_text("{bad", "x", True)
        with self.assertRaises(ValueError):
            cfg._parse_config_text("[1]", "x", True)
        parser = cfg._parse_config_text("[benchmark]\nevent = cycles\n", "x", False)
        self.assertTrue(parser.has_section("benchmark"))
        with self.assertRaises(ValueError):
            cfg._parse_config_text("[unclosed", "x", False)

    def test_perfconfig_parser_missing_and_invalid(self):

        self.assertIsNone(cfg._perfconfig_parser("/does/not/exist.ini"))
        path = _write_file(self, "[unclosed\n")
        self.assertIsNone(cfg._perfconfig_parser(path))
        with patch("builtins.open", side_effect=OSError("no")):
            self.assertIsNone(cfg._perfconfig_parser_cached("/x.ini", 1, 2, 3))
        with patch("builtins.open", mock_open(read_data=b"\xff\xfe")):
            self.assertIsNone(cfg._perfconfig_parser_cached("/y.ini", 1, 2, 3))


class TestSectionBuilding(unittest.TestCase):
    def test_section_from_entries_event_flattening(self):

        out = cfg._section_from_entries(
            {
                "event": ["cycles", "ipc,branches"],
                "samples": [1, 2],
                "single": 9,
                "nested.key": 3,
            },
            {},
        )
        self.assertEqual(out["event"], ["cycles", "ipc", "branches"])
        self.assertEqual(out["samples"], [1, 2])
        self.assertEqual(out["single"], 9)
        self.assertEqual(out["nested"], {"key": 3})

    def test_parse_section_value_fallback_and_alias(self):

        aliases = {"core": "cycles,ipc"}
        self.assertEqual(
            cfg._parse_section_value("event", "@core", aliases), ["cycles", "ipc"]
        )
        self.assertEqual(cfg._parse_section_value("x", "{baditem}", {}), "{baditem}")
        self.assertEqual(cfg._parse_section_value("x", "3", {}), 3)

    def test_descend_and_set_section_key(self):

        out = {}
        cfg._set_section_key(out, "a.b.c", 1)
        self.assertEqual(out, {"a": {"b": {"c": 1}}})
        cfg._set_section_key(out, "", 9)
        cfg._set_section_key(out, ".", 9)
        self.assertEqual(out, {"a": {"b": {"c": 1}}})
        listed = {"a": [{"x": 1}]}
        cfg._set_section_key(listed, "a.y", 2)
        self.assertEqual(listed["a"], [{"x": 1, "y": 2}])
        scalar = {"a": 5}
        cfg._set_section_key(scalar, "a.y", 2)
        self.assertEqual(scalar, {"a": {"y": 2}})
        bad_list = {"a": [5]}
        detached = cfg._descend(bad_list, "a")
        self.assertEqual(detached, {})
        self.assertEqual(bad_list, {"a": [5]})
        self.assertEqual(cfg._pin_first([{"a": 1}, {"b": 2}]), [{"a": 1}])
        self.assertEqual(cfg._pin_first([]), [])
        self.assertEqual(cfg._pin_first(5), 5)

    def test_parser_entries_history_and_accumulation(self):

        parser = cfg._perfconfig_parser_from_text("[s]\na = 1\na = 2\na = 3\nempty =\n")
        self.assertEqual(cfg._parser_entries(parser, "s"), {"a": ["1", "2", "3"]})
        self.assertEqual(cfg._parser_entries(None, "s"), {})
        self.assertEqual(cfg._parser_entries(parser, "missing"), {})
        fake = SimpleNamespace(_sections={}, items=lambda section: [("a", "9")])
        self.assertEqual(cfg._history(fake, "s"), [("a", "9")])

    def test_parser_aliases_and_normalize(self):

        parser = cfg._perfconfig_parser_from_text(
            f"[{cfg._GLOBAL_ALIASES}]\n@ = cycles\n@Core = ipc\n"
        )
        self.assertEqual(cfg._parser_aliases(parser), {"core": "ipc"})
        self.assertEqual(cfg._parser_aliases(None), {})
        plain = cfg._perfconfig_parser_from_text("[s]\na = 1\n")
        self.assertEqual(cfg._parser_aliases(plain), {})
        payload = {"a": [1, {"b": 2}]}
        self.assertEqual(cfg._normalize_perfconfig_value(payload), payload)

    def test_split_top_level_and_atoms(self):

        self.assertEqual(
            cfg._split_top_level("a, 'b,c', [d,e], f"), ["a", "'b,c'", "[d,e]", "f"]
        )
        self.assertEqual(
            cfg._split_top_level("a b  c", commas=False, whitespace=True),
            ["a", "b", "c"],
        )
        self.assertEqual(cfg._split_top_level('a,"b,c",`d,e`'), ["a", '"b,c"', "`d,e`"])
        self.assertEqual(cfg._split_top_level(""), [])
        self.assertEqual(cfg._parse_atom("'abc'"), "abc")
        self.assertEqual(cfg._parse_atom("{a: 1}"), {"a": 1})
        self.assertEqual(cfg._parse_atom("[1, 2]"), [1, 2])
        self.assertEqual(cfg._parse_atom("1,2"), [1, 2])

    def test_perfconfig_dict_history(self):

        mapping = cfg._PerfconfigDict()
        mapping["a"] = 1
        mapping["a"] = 2
        mapping["a"] = [3]
        mapping["b"] = None
        self.assertEqual(mapping["a"], [3])
        self.assertEqual(mapping.entries, [("a", 1), ("a", [3]), ("b", None)])

    def test_join_line_continuations_and_hoist_aliases(self):

        text = "a\\\n b\nc\n"
        self.assertEqual(cfg._join_line_continuations(text), "a b\nc\n")
        self.assertEqual(cfg._join_line_continuations("a\\\n"), "a")
        hoisted = cfg._hoist_top_level_aliases("@x = cycles\n[benchmark]\nevent = @x\n")
        self.assertTrue(hoisted.startswith(f"[{cfg._GLOBAL_ALIASES}]"))
        self.assertIn("@x = cycles", hoisted)
        self.assertIn("[benchmark]", hoisted)
        plain = "[benchmark]\nevent = cycles\n"
        self.assertEqual(cfg._hoist_top_level_aliases(plain), plain)
        no_newline = cfg._hoist_top_level_aliases("@x = cycles")
        self.assertIn("@x = cycles\n", no_newline)


class TestAliasExpansion(unittest.TestCase):
    def test_alias_events_expansion_cycles_and_quotes(self):

        aliases = {"core": "cycles,ipc", "a": "@a", "nested": "@core,branches"}
        self.assertEqual(
            cfg._alias_events("@core", aliases, frozenset()), ["cycles", "ipc"]
        )
        self.assertEqual(
            cfg._alias_events("@core:foo", aliases, frozenset()),
            ["cycles:foo", "ipc:foo"],
        )
        self.assertEqual(cfg._alias_events("@a", aliases, frozenset()), ["@a"])
        self.assertEqual(cfg._alias_events("@zzz", aliases, frozenset()), ["@zzz"])
        self.assertEqual(
            cfg._alias_events("@nested", aliases, frozenset()),
            ["cycles", "ipc", "branches"],
        )
        self.assertEqual(
            cfg._alias_events("x@core.y", aliases, frozenset()), ["xcycles,ipc.y"]
        )
        self.assertEqual(
            cfg._alias_events("'@core'", aliases, frozenset()), ["'@core'"]
        )
        self.assertEqual(cfg._alias_events("a,,b", aliases, frozenset()), ["a", "b"])
        self.assertEqual(cfg._alias_events("@", aliases, frozenset()), ["@"])
        self.assertEqual(
            cfg.expand_perfconfig_aliases("@core", aliases=aliases), "cycles,ipc"
        )
        self.assertEqual(
            cfg.expand_perfconfig_aliases("plain", aliases=aliases), "plain"
        )
        self.assertEqual(cfg.expand_perfconfig_aliases("@core", aliases={}), "@core")

    def test_expand_cli_aliases_forms(self):

        aliases = {"core": "cycles,ipc"}
        self.assertEqual(cfg._expand_cli_aliases([], aliases), [])
        self.assertEqual(cfg._expand_cli_aliases(["x"], {}), ["x"])
        self.assertEqual(
            cfg._expand_cli_aliases(["--", "@core"], aliases), ["--", "@core"]
        )
        self.assertEqual(
            cfg._expand_cli_aliases(["-e", "@core"], aliases),
            ["-e", "cycles,ipc"],
        )
        self.assertEqual(cfg._expand_cli_aliases(["-e", 5], aliases), ["-e", 5])
        self.assertEqual(
            cfg._expand_cli_aliases(["--event=@core"], aliases),
            ["--event=cycles,ipc"],
        )
        self.assertEqual(
            cfg._expand_cli_aliases(["--other=@core"], aliases), ["--other=@core"]
        )
        self.assertEqual(
            cfg._expand_cli_aliases(["-e@core"], aliases), ["-ecycles,ipc"]
        )
        self.assertEqual(cfg._expand_cli_aliases(["@core"], aliases), ["cycles,ipc"])
        self.assertEqual(cfg._expand_cli_aliases(["@core x"], aliases), ["@core x"])
        self.assertEqual(cfg._expand_cli_aliases(["plain"], aliases), ["plain"])
        self.assertEqual(cfg._expand_cli_aliases([5], aliases), [5])


class TestPerfconfigPaths(unittest.TestCase):
    def test_perfconfig_path_walks_up_from_home(self):
        import os

        old_cwd = os.getcwd()
        self.addCleanup(os.chdir, old_cwd)
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            nested = home / "a" / "b"
            nested.mkdir(parents=True)
            (home / cfg._PERFCONFIG).write_text("[benchmark]\n", encoding="utf-8")
            with patch.dict(os.environ, {"HOME": str(home)}):
                os.chdir(nested)
                self.assertEqual(cfg._perfconfig_path(), home / cfg._PERFCONFIG)

    def test_perfconfig_path_none_outside_home(self):
        import os

        old_cwd = os.getcwd()
        self.addCleanup(os.chdir, old_cwd)
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            elsewhere = Path(tmp) / "elsewhere"
            home.mkdir()
            elsewhere.mkdir()
            with patch.dict(os.environ, {"HOME": str(home)}):
                os.chdir(elsewhere)
                self.assertIsNone(cfg._perfconfig_path())

    def test_installed_perfconfig_path_dynamic(self):

        found = cfg._installed_perfconfig_path_dynamic()
        self.assertIsNotNone(found)
        self.assertIn(Path(found).name, cfg._INSTALLED_NAMES)

        class _FakePath:
            def __init__(self, *args):
                self.args = args

            def resolve(self):
                return self

            @property
            def parent(self):
                return self

            def __truediv__(self, other):
                return self

            def is_file(self):
                return False

        with patch.object(cfg, "Path", _FakePath):
            self.assertIsNone(cfg._installed_perfconfig_path_dynamic())

        class _BoomPath(_FakePath):
            def resolve(self):
                raise OSError("bad")

        with patch.object(cfg, "Path", _BoomPath):
            self.assertIsNone(cfg._installed_perfconfig_path_dynamic())

    def test_same_path_and_stamp(self):

        path = _write_file(self, "x")
        self.assertTrue(cfg._same_path(path, path))
        self.assertFalse(cfg._same_path(path, path + ".other"))
        stamp = cfg._perfconfig_stamp(path)
        self.assertIsNotNone(stamp)
        self.assertIsNone(cfg._perfconfig_stamp("/does/not/exist"))

        class _BoomPath:
            def __init__(self, *args):
                pass

            def resolve(self):
                raise OSError("bad")

        with patch.object(cfg, "Path", _BoomPath):
            self.assertFalse(cfg._same_path("a", "b"))

    def test_perfconfig_files_tolerates_cwd_and_home_errors(self):

        with (
            patch.object(cfg.Path, "cwd", Mock(side_effect=OSError("no cwd"))),
            patch.object(cfg.Path, "home", Mock(side_effect=RuntimeError("no home"))),
            patch.object(cfg, "_installed_perfconfig_path", return_value=None),
            patch.object(cfg, "_perfconfig_path", return_value=None),
        ):
            files = cfg._perfconfig_files()
        self.assertIsInstance(files, list)

    def test_perfconfig_path_oserrors_and_missing(self):
        import os

        old_cwd = os.getcwd()
        self.addCleanup(os.chdir, old_cwd)
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            home.mkdir()
            with (
                patch.dict(os.environ, {"HOME": str(home)}),
                patch.object(cfg.Path, "cwd", Mock(side_effect=OSError("no cwd"))),
            ):
                self.assertIsNone(cfg._perfconfig_path())
            with (
                patch.dict(os.environ, {"HOME": str(home)}),
                patch.object(cfg.Path, "home", Mock(side_effect=OSError("no home"))),
            ):
                self.assertIsNone(cfg._perfconfig_path())
            nested = home / "sub"
            nested.mkdir()
            with (
                patch.dict(os.environ, {"HOME": str(home)}),
                patch.object(cfg.Path, "is_file", Mock(side_effect=OSError("no"))),
            ):
                os.chdir(nested)
                self.assertIsNone(cfg._perfconfig_path())
            with patch.dict(os.environ, {"HOME": str(home)}):
                os.chdir(nested)
                self.assertIsNone(cfg._perfconfig_path())

    def test_installed_path_tolerates_sysconfig_and_is_file_errors(self):

        class _FakePath:
            def __init__(self, *args):
                self.args = args

            def resolve(self):
                return self

            @property
            def parent(self):
                return self

            def __truediv__(self, other):
                return self

            def is_file(self):
                raise OSError("nope")

        with (
            patch.object(cfg, "Path", _FakePath),
            patch.object(
                cfg.sysconfig, "get_path", Mock(side_effect=RuntimeError("bad"))
            ),
        ):
            self.assertIsNone(cfg._installed_perfconfig_path_dynamic())
        files = []
        with patch.object(cfg.Path, "is_file", Mock(side_effect=OSError("no"))):
            cfg._add_config_file(files, "anything")
        self.assertEqual(files, [])

    def test_config_file_cached_oserror_and_explore_defaults_branch(self):

        with patch("builtins.open", side_effect=OSError("no")):
            result = cfg._config_file_cached("/cfg-test.json", 11, 22, 33)
        self.assertTrue(str(result).startswith("cannot read --config"))
        with patch.object(cfg, "perfconfig_value", return_value={"steps": "4"}):
            self.assertEqual(cfg._explore_defaults("analyze"), {"steps": 4})

    def test_protect_restore_option_spaces_and_option_name(self):

        protected = cfg._protect_option_spaces(["--config.x=a b", "plain", 5])
        self.assertEqual(protected[0], "--config.x=a\x1fb")
        self.assertEqual(protected[1:], ["plain", 5])
        self.assertEqual(
            cfg._restore_option_spaces(protected), ["--config.x=a b", "plain", 5]
        )
        parser = argparse.ArgumentParser()
        parser.add_argument("-e", dest="event")
        self.assertEqual(cfg._option_name(parser, "event"), "e")
        self.assertEqual(cfg._option_name(parser, "missing"), "missing")

    def test_parse_value_and_scalar_branches(self):

        self.assertEqual(cfg.parse_value("module://x"), "module://x")
        self.assertEqual(cfg.parse_value("{a: 1, b: x}"), {"a": 1, "b": "x"})
        self.assertEqual(cfg.parse_value("(1, 2)"), (1, 2))
        self.assertEqual(cfg.parse_value("a: 1"), {"a": 1})
        self.assertEqual(cfg.parse_override_value("abc"), "abc")
        self.assertEqual(cfg.parse_override_value('{"a": 1}'), {"a": 1})
        self.assertEqual(cfg._parse_scalar("1.5"), 1.5)
        self.assertEqual(cfg._parse_scalar("inf"), "inf")
        self.assertEqual(cfg._parse_scalar("true"), True)
        self.assertEqual(cfg._parse_scalar("nope"), "nope")

    def test_resolve_config_walk(self):

        config = {"a": {"b": "3"}, "list": [{"c": "4"}], "keep": 1}
        resolved = cfg.resolve_config(
            config,
            {
                "a.b": lambda value: int(value) * 10,
                "list.c": lambda value: (_ for _ in ()).throw(ValueError("bad")),
            },
        )
        self.assertEqual(resolved, {"a": {"b": 30}, "list": [{"c": "4"}], "keep": 1})
        self.assertEqual(cfg.resolve_config("x", {"a": str}), "x")
        self.assertEqual(cfg.resolve_config({"a": 1}, None), {"a": 1})

    def test_explore_int_float_default_lookup(self):

        with patch.object(cfg, "_explore_defaults", return_value={"steps": 4}):
            self.assertEqual(cfg.explore_int_value({}, "steps"), 4)
        with patch.object(cfg, "_explore_defaults", return_value={"time_budget": 1.25}):
            self.assertEqual(cfg.explore_float_value({}, "time_budget"), 1.25)

    def test_apply_perfconfig_duplicate_values(self):

        path = _write_file(self, "[benchmark]\nsamples = 1\nsamples = 2\n")
        out = cfg.apply_perfconfig(_parser(), ["prog"], "benchmark", config_path=path)
        self.assertIn("--samples=1", out)
        self.assertIn("--samples=2", out)

    def test_parse_explore_defaults_shapes(self):

        self.assertEqual(cfg._parse_explore_defaults("nope"), {})
        self.assertEqual(
            cfg._parse_explore_defaults(
                {"time_budget": "1.5", "steps": "0x10", "bad": "x", "n": 2.9}
            ),
            {"time_budget": 1.5, "steps": 16, "bad": "x", "n": 2},
        )
        self.assertEqual(
            cfg._parse_explore_defaults({"time_budget": "bad", "steps": "bad"}),
            {"time_budget": "bad", "steps": "bad"},
        )
