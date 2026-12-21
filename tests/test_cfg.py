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

import argparse
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from perf import cfg as cg


class TestPerfconfigEntries(unittest.TestCase):
    def _write(self, text):
        handle = tempfile.NamedTemporaryFile(
            "w", suffix=".perfconfig", delete=False, encoding="utf-8"
        )
        with handle:
            handle.write(text)
        self.addCleanup(os.unlink, handle.name)
        return handle.name

    def test_entries_are_scoped_to_the_section(self):
        path = self._write("[view]\nstat = p50\n# comment\n\n[plot]\nlogy = true\n")
        self.assertEqual(cg.perfconfig_entries("view", path), {"stat": "p50"})
        self.assertEqual(cg.perfconfig_entries("plot", path), {"logy": "true"})
        self.assertEqual(cg.perfconfig_entries("compare", path), {})

    def test_duplicate_entries_are_collected_in_order(self):
        path = self._write("[view]\nstat=a\nstat=b\nother=c\n")
        self.assertEqual(
            cg.perfconfig_entries("view", path),
            {"stat": ["a", "b"], "other": "c"},
        )

    def test_empty_values_and_inline_comments_are_stripped(self):
        path = self._write("[view]\nstat = min  # one row\nempty =\n; ignored\n")
        self.assertEqual(cg.perfconfig_entries("view", path), {"stat": "min"})

    def test_invalid_or_missing_file_returns_empty_entries(self):
        self.assertEqual(cg.perfconfig_entries("view", "/does/not/exist"), {})
        path = self._write("[view\nnope\n")
        self.assertEqual(cg.perfconfig_entries("view", path), {})

    def test_nearest_perfconfig_is_used(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            child = root / "a" / "b"
            child.mkdir(parents=True)
            (root / ".perfconfig").write_text("[view]\nstat = root\n")
            (root / "a" / ".perfconfig").write_text("[view]\nstat = near\n")
            with patch.object(cg.Path, "cwd", return_value=child):
                self.assertEqual(
                    cg.perfconfig_entries("view"),
                    {"stat": "near"},
                )


class TestApplyPerfconfig(unittest.TestCase):
    def _write(self, text):
        handle = tempfile.NamedTemporaryFile(
            "w", suffix=".perfconfig", delete=False, encoding="utf-8"
        )
        with handle:
            handle.write(text)
        self.addCleanup(os.unlink, handle.name)
        return handle.name

    def test_duplicate_events_are_injected_as_separate_flags(self):
        parser = argparse.ArgumentParser()
        parser.add_argument("--event", action="append")
        parser.add_argument("target", nargs="*")
        path = self._write("[analyze]\nevent=assembly-intel\nevent=source\n")
        argv = cg.apply_perfconfig(parser, ["a.out:main"], "analyze", path)
        self.assertEqual(
            argv, ["--event=assembly-intel", "--event=source", "a.out:main"]
        )
        args = parser.parse_args(argv)
        self.assertEqual(args.event, ["assembly-intel", "source"])

    def test_flags_from_config(self):
        parser = argparse.ArgumentParser()
        parser.add_argument("--json", action="store_true")
        parser.add_argument("--dry-run", action="store_true")
        parser.add_argument("target", nargs="*")
        path = self._write("[view]\njson = true\ndry-run = true\nunknown = 1\n")
        argv = cg.apply_perfconfig(parser, ["data/"], "view", path)
        self.assertEqual(argv, ["--json", "--dry-run", "data/"])
        args = parser.parse_args(argv)
        self.assertTrue(args.dry_run)
        self.assertTrue(args.json)

    def test_cli_wins_and_skip_and_prepend(self):
        parser = argparse.ArgumentParser()
        sub = parser.add_subparsers(dest="command")
        tune = sub.add_parser("tune")
        tune.add_argument("--dry-run", action="store_true")
        tune.add_argument("--json", action="store_true")
        parser.add_argument("--json", action="store_true")
        path = self._write("[system]\ndry-run = true\njson = true\n")
        argv = cg.apply_perfconfig(
            parser,
            ["tune", "--dry-run"],
            "system",
            path,
            options=tune,
            prepend=True,
        )
        self.assertEqual(argv, ["tune", "--json", "--dry-run"])

    def test_invalid_boolean_is_rejected(self):
        parser = argparse.ArgumentParser()
        parser.add_argument("--dry-run", action="store_true")
        path = self._write("[view]\ndry-run = sometimes\n")
        with self.assertRaises(SystemExit):
            cg.apply_perfconfig(parser, [], "view", path)


class TestEventAliases(unittest.TestCase):
    def _write(self, text):
        handle = tempfile.NamedTemporaryFile(
            "w", suffix=".perfconfig", delete=False, encoding="utf-8"
        )
        with handle:
            handle.write(text)
        self.addCleanup(os.unlink, handle.name)
        return handle.name

    def test_shipped_perfconfig_defines_common_groups(self):
        path = Path(__file__).resolve().parent.parent / ".perfconfig"
        aliases = cg.perfconfig_aliases(path)
        self.assertEqual(aliases["core"], "cycles,instructions")
        for name in ("cache", "branch", "memory", "tlb", "stalls", "topdown"):
            self.assertIn(name, aliases)
        for name in ("asm", "asm-intel"):
            self.assertEqual(aliases[name], "assembly-intel")
        self.assertEqual(aliases["asm-att"], "assembly-att")
        for name in (
            "asm-flow",
            "asm-intel-flow",
            "asm-att-flow",
            "assembly-intel-flow",
            "assembly-att-flow",
        ):
            self.assertNotIn(name, aliases)
        self.assertEqual(aliases["ipc"], "(instructions/cycles)")
        for name in ("hw", "sw", "cpi", "branch-miss-rate", "cache-miss-rate"):
            self.assertIn(name, aliases)
        for name in ("l1d-miss-rate", "l1i-miss-rate", "llc-miss-rate"):
            self.assertIn(name, aliases)
        for name in ("dtlb-miss-rate", "itlb-miss-rate", "stall-rate"):
            self.assertIn(name, aliases)

    def test_aliases_are_read_from_the_global_section(self):
        path = self._write(
            "@core = cycles,instructions\n"
            "@front = @core,branch-misses\n"
            "@mem = cache-references,cache-misses\n"
        )
        self.assertEqual(
            cg.perfconfig_aliases(path),
            {
                "core": "cycles,instructions",
                "front": "@core,branch-misses",
                "mem": "cache-references,cache-misses",
            },
        )

    def test_alias_and_aliases_sections_are_ignored(self):
        path = self._write(
            "[aliases]\n@core = cycles,instructions\n[alias]\n@mem = LLC-loads\n"
        )
        self.assertEqual(cg.perfconfig_aliases(path), {})

    def test_global_aliases_ignore_empty_values(self):
        path = self._write("@core =\n@mem = LLC-loads\n")
        self.assertEqual(cg.perfconfig_aliases(path), {"mem": "LLC-loads"})
        self.assertEqual(cg.perfconfig_aliases("/does/not/exist"), {})

    def test_expansion_is_recursive_and_handles_modifiers(self):
        path = self._write(
            "@core = cycles,instructions\n"
            "@front = @core,branch-misses\n"
            "@mem = cache-references,cache-misses\n"
        )
        self.assertEqual(
            cg.expand_perfconfig_aliases("@front", path=path),
            "cycles,instructions,branch-misses",
        )
        self.assertEqual(
            cg.expand_perfconfig_aliases("@core:u", path=path),
            "cycles:u,instructions:u",
        )
        self.assertEqual(
            cg.expand_perfconfig_aliases("@mem,branch-misses", path=path),
            "cache-references,cache-misses,branch-misses",
        )
        self.assertEqual(
            cg.expand_perfconfig_aliases("@missing", path=path), "@missing"
        )
        self.assertEqual(
            cg.expand_perfconfig_aliases("cpu/foo/@bar/", path=path), "cpu/foo/@bar/"
        )
        self.assertEqual(cg.expand_perfconfig_aliases(7, path=path), "7")

    def test_alias_cycles_are_left_unexpanded(self):
        path = self._write("@a = @b\n@b = @a\n")
        self.assertEqual(cg.expand_perfconfig_aliases("@a", path=path), "@a")

    def test_aliases_compose_inside_expressions(self):
        path = self._write(
            "@ipc = (instructions/cycles)\n"
            "@slow = (@ipc/operations)\n"
            "@total = (@ipc+@cpi)\n"
            "@cpi = (cycles/instructions)\n"
        )
        self.assertEqual(
            cg.expand_perfconfig_aliases("@ipc", path=path), "(instructions/cycles)"
        )
        self.assertEqual(
            cg.expand_perfconfig_aliases("@ipc/operations", path=path),
            "(instructions/cycles)/operations",
        )
        self.assertEqual(
            cg.expand_perfconfig_aliases("@slow", path=path),
            "((instructions/cycles)/operations)",
        )
        self.assertEqual(
            cg.expand_perfconfig_aliases("@total", path=path),
            "((instructions/cycles)+(cycles/instructions))",
        )
        self.assertEqual(
            cg.expand_perfconfig_aliases("@ipc,@cpi", path=path),
            "(instructions/cycles),(cycles/instructions)",
        )
        self.assertEqual(cg.expand_perfconfig_aliases("ipc", path=path), "ipc")

    def test_aliases_combine_with_pandas_expressions(self):
        parser = argparse.ArgumentParser()
        parser.add_argument("-e", "--event", action="append")
        parser.add_argument("target", nargs="*")
        path = self._write(
            "@ipc = (instructions/cycles)\n@cpi = (cycles/instructions)\n"
        )
        self.assertEqual(
            cg.expand_perfconfig_aliases("@ipc.clip(0, 1)", path=path),
            "(instructions/cycles).clip(0, 1)",
        )
        self.assertEqual(
            cg.expand_perfconfig_aliases("(@ipc).rolling(2).mean()", path=path),
            "((instructions/cycles)).rolling(2).mean()",
        )
        self.assertEqual(
            cg.expand_perfconfig_aliases("@ipc/@cpi", path=path),
            "(instructions/cycles)/(cycles/instructions)",
        )
        self.assertEqual(
            cg.expand_perfconfig_aliases("@ipc.clip(0, 1),@cpi", path=path),
            "(instructions/cycles).clip(0, 1),(cycles/instructions)",
        )
        self.assertEqual(
            cg.expand_perfconfig_aliases("ipc.clip(0, 1)", path=path),
            "ipc.clip(0, 1)",
        )
        self.assertEqual(
            cg.apply_perfconfig(
                parser, ["-e", "@ipc.clip(0, 1)", "data/"], "view", path
            ),
            ["-e", "(instructions/cycles).clip(0, 1)", "data/"],
        )
        self.assertEqual(
            cg.apply_perfconfig(
                parser, ["-e", "(@ipc).rolling(2).mean()", "data/"], "view", path
            ),
            ["-e", "((instructions/cycles)).rolling(2).mean()", "data/"],
        )
        self.assertEqual(
            cg.apply_perfconfig(
                parser,
                ["--event=@ipc.clip(0, 1)", "data/"],
                "view",
                path,
            ),
            ["--event=(instructions/cycles).clip(0, 1)", "data/"],
        )
        self.assertEqual(
            cg.apply_perfconfig(
                parser, ["--sort-by=@ipc.clip(0, 1)", "data/"], "view", path
            ),
            ["--sort-by=(instructions/cycles).clip(0, 1)", "data/"],
        )

    def test_split_commas_respects_nesting_and_quotes(self):
        self.assertEqual(cg._split_commas("a, b"), ["a", "b"])
        self.assertEqual(
            cg._split_commas("f(a, b), g([1, 2], 'x, y')"),
            ["f(a, b)", "g([1, 2], 'x, y')"],
        )
        self.assertEqual(cg._split_commas(""), [])
        self.assertEqual(cg._split_commas("a\\,b,c"), ["a\\", "b", "c"])
        self.assertEqual(cg._split_commas("a{b, c},d"), ["a{b, c}", "d"])

    def test_apply_perfconfig_expands_config_and_cli_events(self):
        parser = argparse.ArgumentParser()
        parser.add_argument("-e", "--event", action="append")
        parser.add_argument("target", nargs="*")
        path = self._write(
            "@core = cycles,instructions\n[analyze]\nevent = @core,branch-misses\n"
        )
        self.assertEqual(
            cg.apply_perfconfig(parser, ["a.out:main"], "analyze", path),
            ["--event=cycles,instructions,branch-misses", "a.out:main"],
        )
        self.assertEqual(
            cg.apply_perfconfig(parser, ["-e", "@core", "a.out:main"], "analyze", path),
            ["-e", "cycles,instructions", "a.out:main"],
        )
        self.assertEqual(
            cg.apply_perfconfig(parser, ["-e@core:u", "a.out:main"], "analyze", path),
            ["-ecycles:u,instructions:u", "a.out:main"],
        )
        self.assertEqual(
            cg.apply_perfconfig(
                parser, ["--event=@core", "a.out:main"], "analyze", path
            ),
            ["--event=cycles,instructions", "a.out:main"],
        )

    def test_cli_alias_expansion_stops_at_double_dash(self):
        parser = argparse.ArgumentParser()
        parser.add_argument("-e", "--event", action="append")
        parser.add_argument("target", nargs="*")
        path = self._write("@core = cycles,instructions\n")
        self.assertEqual(
            cg.apply_perfconfig(parser, ["--", "@core"], "analyze", path),
            ["--", "@core"],
        )
        self.assertEqual(
            cg.apply_perfconfig(parser, [7, "@core"], "analyze", path),
            [7, "cycles,instructions"],
        )

    def test_invalid_alias_file_returns_empty_aliases(self):
        path = self._write("[aliases\n@core = cycles\n")
        self.assertEqual(cg.perfconfig_aliases(path), {})


class TestGenericConfig(unittest.TestCase):
    def test_normalize_flattens_dicts_and_alternatives(self):
        self.assertEqual(
            cg.normalize_config(
                {
                    "figure": {"figsize": [6, 4]},
                    "cache": [{"hit_rate": 50}, {"hit_rate": 100}],
                }
            ),
            {"figure.figsize": [6, 4], "cache.hit_rate": [50, 100]},
        )
        out = {}
        self.assertEqual(cg._flatten_config("", {"a": 1}, out), {"a": 1})
        self.assertEqual(cg._add_flat(out, "a", 2), None)
        self.assertEqual(out, {"a": [1, 2]})
        self.assertTrue(cg._has_dict([1, {"a": 1}]))
        self.assertFalse(cg._has_dict([1, 2]))
        self.assertEqual(cg._dict_entries([[{"a": 1}], {"b": 2}]), [{"a": 1}, {"b": 2}])

    def test_resolve_config_applies_path_resolvers_to_leaves_and_sweeps(self):
        config = {
            "stack": [{"size": "auto", "align": "auto", "mode": "zero"}],
            "name": "auto",
            "bad": "auto",
        }
        out = cg.resolve_config(
            config,
            {
                "stack.size": lambda value: 4096,
                "stack.align": lambda value: 16,
                "bad": lambda value: (_ for _ in ()).throw(ValueError("bad")),
            },
        )
        self.assertEqual(
            out,
            {
                "stack": [{"size": 4096, "align": 16, "mode": "zero"}],
                "name": "auto",
                "bad": "auto",
            },
        )
        self.assertEqual(config["stack"][0]["size"], "auto")
        self.assertIsNot(out, config)
        self.assertEqual(cg.resolve_config(config), config)
        self.assertIsNot(cg.resolve_config(config), config)

    def test_deep_merge_replaces_scalars_and_merges_dicts(self):
        base = {"a": {"b": 1, "c": 2}, "d": 3}
        self.assertEqual(
            cg._deep_merge(base, {"a": {"c": 4}, "d": 5}),
            {"a": {"b": 1, "c": 4}, "d": 5},
        )
        self.assertEqual(cg._deep_merge({"a": 1}, 2), 2)
        self.assertEqual(cg._deep_merge(1, {"a": 2}), {"a": 2})


class TestOptionHelpers(unittest.TestCase):
    def test_option_helpers(self):
        parser = argparse.ArgumentParser()
        parser.add_argument("--json", action="store_true")
        parser.add_argument("--dry-run", action="store_true")
        self.assertTrue(cg._known(parser, "json"))
        self.assertTrue(cg._known(parser, "config.style", ("config.",)))
        self.assertFalse(cg._known(parser, "config.style"))
        self.assertEqual(cg._aliases(parser, "dry_run"), {"dry-run", "dry_run"})
        self.assertTrue(cg._flag_only(parser, "dry-run"))
        self.assertTrue(cg._flag_only(parser, "json"))
        self.assertEqual(
            cg._given(["-m", "latency", "--event=cycles", "--", "--quiet"]),
            {"m", "event"},
        )
        self.assertTrue(cg._truthy("ON"))
        self.assertFalse(cg._truthy("off"))
        self.assertIsNone(cg._truthy("sometimes"))


class TestCoverageGaps(unittest.TestCase):
    def _write(self, text):
        handle = tempfile.NamedTemporaryFile(
            "w", suffix=".perfconfig", delete=False, encoding="utf-8"
        )
        with handle:
            handle.write(text)
        self.addCleanup(os.unlink, handle.name)
        return handle.name

    def test_perfconfig_value_handles_none_list_and_str(self):
        self.assertEqual(cg._perfconfig_value(None), "")
        self.assertEqual(cg._perfconfig_value(["a", "b"]), "a\nb")
        self.assertEqual(cg._perfconfig_value("  x  "), "x")

    def test_perfconfig_path_handles_cwd_failure(self):
        with patch.object(cg.Path, "cwd", side_effect=OSError("denied")):
            self.assertIsNone(cg._perfconfig_path())

    def test_perfconfig_path_ignores_isfile_errors_and_returns_none(self):
        with tempfile.TemporaryDirectory() as tmp:
            child = Path(tmp) / "sub"
            child.mkdir()
            with (
                patch.object(cg.Path, "cwd", return_value=child),
                patch.object(cg.Path, "home", return_value=Path(tmp)),
                patch.object(cg.Path, "is_file", side_effect=OSError("denied")),
            ):
                self.assertIsNone(cg._perfconfig_path())
                self.assertEqual(cg.perfconfig_entries("view"), {})
            with (
                patch.object(cg.Path, "cwd", return_value=child),
                patch.object(cg.Path, "home", return_value=Path(tmp)),
            ):
                self.assertEqual(cg.perfconfig_entries("view"), {})

    def test_triple_duplicate_entries_stay_a_list(self):
        path = self._write("[view]\nstat=a\nstat=b\nstat=c\n")
        self.assertEqual(cg.perfconfig_entries("view", path), {"stat": ["a", "b", "c"]})

    def test_history_fallback_without_entries_attr(self):
        path = self._write("[view]\nstat = p50\n")
        with patch.object(cg, "_PerfconfigDict", dict):
            self.assertEqual(cg.perfconfig_entries("view", path), {"stat": "p50"})

    def test_option_name_falls_back_to_short_flag(self):
        parser = argparse.ArgumentParser()
        parser.add_argument("-m", "--mode", default=None)
        self.assertEqual(cg._option_name(parser, "mode"), "mode")
        parser2 = argparse.ArgumentParser()
        parser2.add_argument("-x", dest="extra")
        self.assertEqual(cg._option_name(parser2, "extra"), "x")
        self.assertEqual(cg._option_name(parser2, "missing"), "missing")
        parser3 = argparse.ArgumentParser()
        parser3.add_argument("target", nargs="*")
        self.assertEqual(cg._option_name(parser3, "target"), "target")

    def test_event_skipped_when_list_given_without_event(self):
        parser = argparse.ArgumentParser()
        parser.add_argument("--event", action="append", default=None)
        parser.add_argument("--list", action="store_true")
        parser.add_argument("target", nargs="*")
        path = self._write("[analyze]\nevent = assembly-intel\n")
        argv = cg.apply_perfconfig(parser, ["--list", "a.out:main"], "analyze", path)
        self.assertEqual(argv, ["--list", "a.out:main"])

    def test_false_flag_is_not_injected(self):
        parser = argparse.ArgumentParser()
        parser.add_argument("--dry-run", action="store_true")
        parser.add_argument("target", nargs="*")
        path = self._write("[view]\ndry-run = false\n")
        argv = cg.apply_perfconfig(parser, ["data/"], "view", path)
        self.assertEqual(argv, ["data/"])

    def test_skip_callback_suppresses_entries(self):
        parser = argparse.ArgumentParser()
        parser.add_argument("--event", action="append", default=None)
        parser.add_argument("target", nargs="*")
        path = self._write("[analyze]\nevent = assembly-intel\n")
        argv = cg.apply_perfconfig(
            parser,
            ["a.out:main"],
            "analyze",
            path,
            skip=lambda key, value, cmd, given: True,
        )
        self.assertEqual(argv, ["a.out:main"])


class TestCfgKeyPrefix(unittest.TestCase):
    def _write(self, text):
        handle = tempfile.NamedTemporaryFile(
            "w", suffix=".perfconfig", delete=False, encoding="utf-8"
        )
        with handle:
            handle.write(text)
        self.addCleanup(os.unlink, handle.name)
        return handle.name

    def test_config_prefixed_keys_are_ignored(self):
        parser = argparse.ArgumentParser()
        parser.add_argument("--event", action="append", default=None)
        parser.add_argument("target", nargs="*")
        path = self._write("[analyze]\nconfig.event = assembly-intel\n")
        argv = cg.apply_perfconfig(
            parser,
            ["a.out:main"],
            "analyze",
            path,
            dotted_keys=("config.", "data."),
        )
        self.assertEqual(argv, ["a.out:main"])

    def test_unprefixed_keys_still_work(self):
        parser = argparse.ArgumentParser()
        parser.add_argument("--event", action="append", default=None)
        parser.add_argument("target", nargs="*")
        path = self._write("[analyze]\nevent = assembly-intel\n")
        argv = cg.apply_perfconfig(
            parser,
            ["a.out:main"],
            "analyze",
            path,
            dotted_keys=("config.", "data."),
        )
        self.assertEqual(argv, ["--event=assembly-intel", "a.out:main"])

    def test_helpers_exposed(self):
        for name in (
            "_deep_merge",
            "_flatten_config",
            "_given",
            "_truthy",
            "normalize_config",
            "resolve_config",
            "apply_perfconfig",
            "expand_config_args",
        ):
            self.assertTrue(hasattr(cg, name), name)


class TestPerfconfigInputHandling(unittest.TestCase):
    def _write(self, text, mode="w"):
        handle = tempfile.NamedTemporaryFile(mode, suffix=".perfconfig", delete=False)
        with handle:
            handle.write(text)
        self.addCleanup(os.unlink, handle.name)
        return handle.name

    def test_unreadable_perfconfig_returns_empty_entries_and_aliases(self):
        path = self._write(b"\xff\xfe", mode="wb")
        self.assertEqual(cg.perfconfig_entries("view", path), {})
        self.assertEqual(cg.perfconfig_aliases(path), {})

    def test_alias_expansion_skips_empty_tokens(self):
        path = self._write("@core = cycles,instructions\n")
        self.assertEqual(
            cg.expand_perfconfig_aliases(" , @core , , ", path=path),
            "cycles,instructions",
        )

    def test_cli_alias_expansion_preserves_plain_at_arguments(self):
        path = self._write("@core = cycles,instructions\n[view]\n")
        parser = argparse.ArgumentParser()
        parser.add_argument("target", nargs="*")
        self.assertEqual(
            cg.apply_perfconfig(parser, ["name@host"], "view", path),
            ["name@host"],
        )

    def test_empty_config_key_is_preserved(self):
        parser = argparse.ArgumentParser()
        parser.add_argument("target", nargs="*")
        self.assertEqual(
            cg.expand_config_args(parser, ["--=value"], ("config.",)),
            ["--=value"],
        )

    def test_false_optional_boolean_is_skipped(self):
        parser = argparse.ArgumentParser()
        parser.add_argument("--json", nargs="?", const=True, default=None)
        parser.add_argument("target", nargs="*")
        path = self._write("[view]\njson = false\n")
        self.assertEqual(
            cg.apply_perfconfig(parser, ["data/"], "view", path),
            ["data/"],
        )

    def test_tail_option_is_inserted_before_double_dash(self):
        parser = argparse.ArgumentParser()
        parser.add_argument("--json", nargs="?", const=True, default=None)
        parser.add_argument("target", nargs="*")
        path = self._write("[view]\njson = true\n")
        self.assertEqual(
            cg.apply_perfconfig(parser, ["--", "data/"], "view", path),
            ["--json", "--", "data/"],
        )


class TestAliasRegression(unittest.TestCase):
    def _write(self, text):
        handle = tempfile.NamedTemporaryFile(
            "w", suffix=".perfconfig", delete=False, encoding="utf-8"
        )
        with handle:
            handle.write(text)
        self.addCleanup(os.unlink, handle.name)
        return handle.name

    def test_aliases_include_option_string_aliases(self):
        parser = argparse.ArgumentParser()
        parser.add_argument("-e", "--event", action="append")
        parser.add_argument("-g", "--group-by", dest="groupby")
        self.assertEqual(cg._aliases(parser, "event"), {"event", "e"})
        self.assertEqual(cg._aliases(parser, "e"), {"event", "e"})
        self.assertEqual(cg._aliases(parser, "groupby"), {"groupby", "g", "group-by"})

    def test_cli_alias_expansion_does_not_corrupt_filters_or_snippets(self):
        parser = argparse.ArgumentParser()
        parser.add_argument("-e", "--event", action="append")
        parser.add_argument("-f", "--filter")
        parser.add_argument("--sort-by")
        parser.add_argument("target", nargs="*")
        path = self._write("@mem = LLC-loads\n@ipc = (instructions/cycles)\n")
        self.assertEqual(
            cg.apply_perfconfig(
                parser,
                ["-e", "@mem", "--filter", 'name == "@mem"', "data/"],
                "view",
                path,
            ),
            ["-e", "LLC-loads", "--filter", 'name == "@mem"', "data/"],
        )
        self.assertEqual(
            cg.apply_perfconfig(
                parser,
                ["--filter=name == '@mem'", "--event=@mem", "data/"],
                "view",
                path,
            ),
            ["--filter=name == '@mem'", "--event=LLC-loads", "data/"],
        )
        self.assertEqual(
            cg.apply_perfconfig(
                parser,
                ["mov eax, @mem", "--", "@mem"],
                "view",
                path,
            ),
            ["mov eax, @mem", "--", "@mem"],
        )
        self.assertEqual(
            cg.apply_perfconfig(
                parser,
                ["--sort-by=@ipc", "data/"],
                "view",
                path,
            ),
            ["--sort-by=(instructions/cycles)", "data/"],
        )
