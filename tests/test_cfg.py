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
import io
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
                entries = cg.perfconfig_entries("view")
                self.assertEqual(entries["stat"], "near")
                self.assertIn("event", entries)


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
        for name in (
            "cache",
            "branch",
            "memory",
            "mem",
            "tlb",
            "stalls",
            "topdown",
        ):
            self.assertIn(name, aliases)
        self.assertIn("peak-rss", aliases["mem"])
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
            "stack": [{"size": "auto", "align": "native"}],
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
                "stack": [{"size": 4096, "align": 16}],
                "name": "auto",
                "bad": "auto",
            },
        )
        self.assertEqual(config["stack"][0]["size"], "auto")
        self.assertEqual(config["stack"][0]["align"], "native")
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


class TestPerfconfigPathAndValueHandling(unittest.TestCase):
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
                patch.object(cg, "_installed_perfconfig_path", return_value=None),
            ):
                self.assertIsNone(cg._perfconfig_path())
                self.assertEqual(cg.perfconfig_entries("view"), {})
            with (
                patch.object(cg.Path, "cwd", return_value=child),
                patch.object(cg.Path, "home", return_value=Path(tmp)),
                patch.object(cg, "_installed_perfconfig_path", return_value=None),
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

    def test_config_prefixed_keys_are_not_native_options(self):
        parser = argparse.ArgumentParser()
        parser.add_argument("--event", action="append", default=None)
        parser.add_argument("target", nargs="*")
        path = self._write("[analyze]\nconfig.event = assembly-intel\n")
        argv = cg.apply_perfconfig(parser, ["a.out:main"], "analyze", path)
        self.assertEqual(argv, ["a.out:main"])
        self.assertEqual(
            cg.perfconfig_section("analyze", path),
            {"config": {"event": "assembly-intel"}},
        )

    def test_unprefixed_keys_still_work(self):
        parser = argparse.ArgumentParser()
        parser.add_argument("--event", action="append", default=None)
        parser.add_argument("target", nargs="*")
        path = self._write("[analyze]\nevent = assembly-intel\n")
        argv = cg.apply_perfconfig(parser, ["a.out:main"], "analyze", path)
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
        parser.add_argument("--output-binary", nargs="?", const=True, default=None)
        parser.add_argument("target", nargs="*")
        path = self._write("[view]\noutput-binary = false\n")
        self.assertEqual(
            cg.apply_perfconfig(parser, ["data/"], "view", path),
            ["data/"],
        )

    def test_tail_option_is_inserted_before_double_dash(self):
        parser = argparse.ArgumentParser()
        parser.add_argument("--output-binary", nargs="?", const=True, default=None)
        parser.add_argument("target", nargs="*")
        path = self._write("[view]\noutput-binary = true\n")
        self.assertEqual(
            cg.apply_perfconfig(parser, ["--", "data/"], "view", path),
            ["--output-binary", "--", "data/"],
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


class TestPerfconfigLayering(unittest.TestCase):
    def _write(self, text):
        handle = tempfile.NamedTemporaryFile(
            "w", suffix=".perfconfig", delete=False, encoding="utf-8"
        )
        with handle:
            handle.write(text)
        self.addCleanup(os.unlink, handle.name)
        return handle.name

    def test_bundled_defaults_are_available(self):
        self.assertEqual(
            cg.perfconfig_value("benchmark", "stack"),
            [{"size": 2097152, "align": "native"}],
        )
        self.assertIsNone(cg.perfconfig_value("benchmark", "stack-auto-size"))
        self.assertEqual(
            cg.perfconfig_value("benchmark", "backend.explore.time_budget"), 30.0
        )
        self.assertEqual(cg.perfconfig_value("benchmark", "backend.explore.steps"), 0)
        self.assertEqual(cg.perfconfig_scalar("compare", "alpha"), 0.05)
        self.assertEqual(cg.perfconfig_scalar("compare", "correction"), "holm")
        self.assertIsNone(cg.perfconfig_value("compare", "on"))
        self.assertIsNone(cg.perfconfig_value("system", "iterations"))
        self.assertIsNone(cg.perfconfig_value("system", "samples"))
        self.assertEqual(cg.perfconfig_value("system", "cpu"), 1)
        self.assertEqual(
            cg.perfconfig_list("benchmark", "mode"), ["latency", "throughput"]
        )
        self.assertEqual(cg.perfconfig_list("benchmark", "event"), ["duration_time"])

    def test_perfconfig_value_uses_patched_section(self):
        def fake_section(section, path=None):
            self.assertEqual(section, "benchmark")
            self.assertIsNone(path)
            return {"backend": {"iterations": {"min": 7}}}

        with patch.object(cg, "perfconfig_section", side_effect=fake_section):
            self.assertEqual(
                cg.perfconfig_value("benchmark", "backend.iterations.min"), 7
            )
            self.assertEqual(
                cg.perfconfig_value("benchmark", "missing", default="d"), "d"
            )

    def test_installed_perfconfig_is_found(self):
        installed = cg._installed_perfconfig_path()
        self.assertIsNotNone(installed)
        self.assertTrue(Path(installed).is_file())
        self.assertEqual(Path(installed).name, "perfconfig")

    def test_explicit_path_reads_only_that_file(self):
        path = self._write("[view]\nstat = p50\n")
        self.assertEqual(cg.perfconfig_entries("view", path), {"stat": "p50"})
        self.assertEqual(cg.perfconfig_section("view", path), {"stat": "p50"})
        self.assertEqual(cg.perfconfig_entries("view", "/does/not/exist"), {})

    def test_discovery_stops_at_nearest_local(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            project = home / "project"
            sub = project / "sub"
            sub.mkdir(parents=True)
            (home / ".perfconfig").write_text("[view]\nstat = home\ngroup-by = file\n")
            (project / ".perfconfig").write_text("[view]\nstat = local\n")
            with (
                patch.object(cg.Path, "cwd", return_value=sub),
                patch.object(cg.Path, "home", return_value=home),
            ):
                entries = cg.perfconfig_entries("view")
            self.assertEqual(entries["stat"], "local")
            self.assertNotEqual(entries["group-by"], "file")
            self.assertIn("event", entries)

    def test_unsupported_keys_are_not_special_cased(self):
        path = self._write(
            "[benchmark]\nexplore.steps = 16\nbackend.explore.steps = 3\n"
        )
        cfg = cg.benchmark_config(path)
        self.assertEqual(cfg["explore"], {"steps": 16})
        self.assertEqual(cfg["backend"]["explore"]["steps"], 3)
        for text, expected in (
            (
                "[benchmark]\nconfig.explore.steps = 16\n",
                {"config": {"explore": {"steps": 16}}},
            ),
            ("[benchmark]\nconfig.dcache = hot\n", {"config": {"dcache": "hot"}}),
        ):
            with self.subTest(text=text):
                self.assertEqual(
                    cg.perfconfig_section("benchmark", self._write(text)),
                    expected,
                )

    def test_section_value_list_and_scalar_forms(self):
        path = self._write("[view]\nevent = [a, b]\nstat = min,median\n")
        self.assertEqual(cg.perfconfig_value("view", "event", path=path), ["a", "b"])
        self.assertEqual(cg.perfconfig_scalar("view", "event", path=path), "b")
        self.assertEqual(
            cg.perfconfig_list("view", "stat", path=path), ["min", "median"]
        )
        self.assertIsNone(cg.perfconfig_value("view", "missing", path=path))
        self.assertEqual(cg.perfconfig_value("view", "missing", "d", path=path), "d")

    def test_perfconfig_keys(self):
        self.assertEqual(
            cg.perfconfig_keys("benchmark", "backend.loop"),
            ("count", "probes", "runs", "target"),
        )
        self.assertEqual(
            cg.perfconfig_keys("benchmark", "backend.external"),
            ("lib", "stdout", "stderr"),
        )
        self.assertEqual(cg.perfconfig_keys("view", "stat"), ())

    def test_benchmark_analyze_optimize_configs(self):
        bench_cfg = cg.benchmark_config()
        for gone in ("event", "mode", "arch", "stack-auto-size", "explore"):
            self.assertNotIn(gone, bench_cfg)
        self.assertIn("explore", bench_cfg["backend"])
        analyze_cfg = cg.analyze_config()
        self.assertEqual(analyze_cfg["mode"], "auto")
        self.assertNotIn("event", analyze_cfg)
        self.assertNotIn("stack-auto-size", analyze_cfg)
        opt_cfg = cg.optimize_config()
        self.assertEqual(opt_cfg["layout"], {"align": 16, "order": "hot-first"})
        self.assertNotIn("explore", opt_cfg)

    def test_explore_helpers_read_perfconfig(self):
        defaults = cg.explore_defaults()
        self.assertEqual(defaults["steps"], 0)
        self.assertEqual(defaults["states"], 0)
        self.assertEqual(defaults["branches"], 0)
        self.assertEqual(defaults["time_budget"], 30.0)
        for gone in (
            "projects_max",
            "explore_cache_max",
            "solve_cache_max",
            "static_table_cache_max",
        ):
            self.assertNotIn(gone, defaults)
        self.assertEqual(cg.explore_default("steps"), 0)
        with self.assertRaises(ValueError):
            cg.explore_default("bogus")
        merged = cg.explore_config({"backend": {"explore": {"steps": 5}}})
        self.assertEqual(merged["steps"], 5)
        self.assertEqual(merged["time_budget"], 30.0)
        self.assertEqual(cg.explore_config(None), defaults)
        self.assertEqual(cg.explore_config({"explore": {"steps": 5}}), defaults)

    def test_groupby_config_columns_and_event_defaults(self):
        groupby = cg.groupby_default("view")
        self.assertEqual(groupby[:3], ["file", "name", "mode"])
        self.assertIn("data.*", groupby)
        columns = cg.config_columns()
        self.assertEqual(len(columns), 14)
        self.assertEqual(columns[0], "config.branch")
        self.assertNotIn("config.heap.mode", columns)
        self.assertNotIn("config.stack.mode", columns)
        self.assertIn("config.thread.priority", columns)
        self.assertEqual(cg.event_defaults("benchmark"), ["duration_time"])
        self.assertIn("source", cg.event_defaults("analyze"))
        self.assertIn("data.*", cg.event_defaults("analyze"))

    def test_plot_config_reads_perfconfig(self):
        base = cg.plot_config(None)
        self.assertEqual(base["figure.figsize"], (25, 20))
        self.assertIs(base["logx"], True)
        self.assertIs(base["logy"], False)
        self.assertNotIn("type", base)
        self.assertNotIn("group-by", base)
        overridden = cg.plot_config({"logx": False})
        self.assertIs(overridden["logx"], False)
        self.assertEqual(overridden["figure.figsize"], (25, 20))

    def test_plot_config_excludes_event_and_sort_keys(self):
        path = self._write(
            "[plot]\nevent = [auto/operations]\nsort-by = -cycles\n"
            "sort_by = -cycles\nlogy = true\n"
        )
        cfg = cg.plot_config(path=path)
        self.assertIs(cfg["logy"], True)
        self.assertNotIn("event", cfg)
        self.assertNotIn("sort-by", cfg)
        self.assertNotIn("sort_by", cfg)

    def test_bundled_config_system_section_precedes_profile(self):
        path = Path(__file__).resolve().parent.parent / "etc" / "perfconfig"
        text = path.read_text(encoding="utf-8")
        self.assertLess(text.index("[system]"), text.index("[profile]"))

    def test_bundled_auto_event_and_sort_defaults(self):
        self.assertEqual(cg.perfconfig_list("plot", "event"), ["auto/operations"])
        self.assertEqual(cg.perfconfig_list("view", "event")[-1], "auto/operations")
        self.assertEqual(cg.perfconfig_list("compare", "event"), ["auto/operations"])
        self.assertEqual(cg.perfconfig_scalar("compare", "sort-by"), "-diff")

    def test_bundled_docs_describe_auto_and_sort_defaults(self):
        root = Path(__file__).resolve().parent.parent
        etc = (root / "etc" / "README.md").read_text(encoding="utf-8")
        self.assertIn("`[compare]`: `event`, `group-by`, `sort-by`", etc)
        self.assertIn("`[plot]`: `type`, `event`", etc)
        cli_readme = (root / "bin" / "README.md").read_text(encoding="utf-8")
        self.assertIn("every measured event per operation", cli_readme)

    def test_line_continuations(self):
        path = self._write(
            "@long = config.branch,\\\n"
            "        config.dcache,\\\n"
            "        config.icache\n"
            "[view]\ngroup-by = @long\n"
        )
        self.assertEqual(
            cg.perfconfig_aliases(path)["long"],
            "config.branch, config.dcache, config.icache",
        )
        self.assertEqual(
            cg.groupby_default("view", path=path),
            ["config.branch", "config.dcache", "config.icache"],
        )

    def test_tuple_and_string_values(self):
        path = self._write("[plot]\nfigure.figsize = (25, 20)\n")
        self.assertEqual(
            cg.perfconfig_value("plot", "figure.figsize", path=path), (25, 20)
        )
        path = self._write("[system]\ncpu = null\n")
        self.assertEqual(cg.perfconfig_value("system", "cpu", path=path), "null")
        path = self._write("[system]\ncpu = none\n")
        self.assertEqual(cg.perfconfig_value("system", "cpu", path=path), "none")

    def test_protect_and_restore_option_spaces(self):
        argv = ["--config.branch=predictable, unpredictable", "plain arg"]
        protected = cg._protect_option_spaces(argv)
        self.assertNotIn(" ", protected[0])
        self.assertEqual(protected[1], "plain arg")
        self.assertEqual(cg._restore_option_spaces(protected), argv)
        self.assertEqual(cg._restore_option_spaces(["no sentinel"]), ["no sentinel"])

    def test_native_value_flattens_lists(self):
        self.assertEqual(cg._native_value("[1, 2]"), "1,2")
        self.assertEqual(cg._native_value("plain"), "plain")
        self.assertEqual(cg._native_value("[hot, cold]"), "hot,cold")

    def test_priority_package_home_nearest_and_stop_above_home(self):
        with tempfile.TemporaryDirectory() as tmp:
            above = Path(tmp)
            (above / ".perfconfig").write_text("[view]\nevent = aboveevent\n")
            home = above / "home"
            project = home / "project"
            deep = project / "a" / "b"
            deep.mkdir(parents=True)
            (home / ".perfconfig").write_text(
                "[view]\nstat = home\ngroup-by = homekey\n", encoding="utf-8"
            )
            (project / ".perfconfig").write_text(
                "[view]\nstat = near\n", encoding="utf-8"
            )
            with (
                patch.object(cg.Path, "cwd", return_value=deep),
                patch.object(cg.Path, "home", return_value=home),
            ):
                entries = cg.perfconfig_entries("view")
            self.assertEqual(entries["stat"], "near")
            self.assertNotEqual(entries["group-by"], "homekey")
            self.assertNotIn("aboveevent", str(entries["event"]))
            self.assertIn("auto/operations", str(entries["event"]))

    def test_home_perfconfig_used_when_no_local_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            deep = home / "x" / "y"
            deep.mkdir(parents=True)
            (home / ".perfconfig").write_text("[view]\nstat = home\n")
            with (
                patch.object(cg.Path, "cwd", return_value=deep),
                patch.object(cg.Path, "home", return_value=home),
            ):
                entries = cg.perfconfig_entries("view")
            self.assertEqual(entries["stat"], "home")

    def test_priority_package_only_without_local_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            deep = home / "x" / "y"
            deep.mkdir(parents=True)
            with (
                patch.object(cg.Path, "cwd", return_value=deep),
                patch.object(cg.Path, "home", return_value=home),
            ):
                entries = cg.perfconfig_entries("view")
            self.assertEqual(entries["stat"], "[min,median,p10,p50,p90,p99,max]")
            self.assertIn("event", entries)

    def test_dict_config_overrides_perfconfig_explore(self):
        merged = cg.explore_config({"backend": {"explore": {"steps": 42}}})
        self.assertEqual(merged["steps"], 42)
        self.assertEqual(merged["time_budget"], 30.0)
        self.assertEqual(merged["states"], 0)

    def test_nested_local_overrides_preserve_containers(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            project = home / "project"
            project.mkdir(parents=True)
            (project / ".perfconfig").write_text(
                "[benchmark]\nfunc.order = random\ncode.align = 32\n"
                "stack.size = 4096\nthread.affinity = 0\n"
                "backend.loop.count = 3\n",
                encoding="utf-8",
            )
            with (
                patch.object(cg.Path, "cwd", return_value=project),
                patch.object(cg.Path, "home", return_value=home),
            ):
                cfg = cg.benchmark_config()
            self.assertEqual(cfg["func"], [{"align": 16, "order": "random"}])
            self.assertEqual(cfg["code"], [{"align": 32}])
            self.assertEqual(
                cfg["stack"],
                [{"size": 4096, "align": "native"}],
            )
            self.assertEqual(
                cfg["thread"],
                [[{"numa": "none", "affinity": 0, "priority": "normal"}]],
            )
            self.assertEqual(cfg["backend"]["loop"]["count"], 3)
            self.assertEqual(cfg["backend"]["loop"]["runs"], 10)

    def test_system_profile_overrides_helper(self):
        path = self._write(
            "[system]\nprofile = latency\nprofile.aslr = true\n"
            "profile.swappiness = 7\n"
            "profile.label = custom\nprofile.nullable = null\n"
            "profile.repeated = 1\nprofile.repeated = 2\n"
        )
        self.assertEqual(cg.system_profile(path), "latency")
        self.assertEqual(
            cg.system_profile_overrides(path),
            {
                "aslr": True,
                "swappiness": 7,
                "label": "custom",
                "nullable": "null",
                "repeated": 2,
            },
        )
        self.assertEqual(cg.system_profile_overrides("/does/not/exist"), {})

    def test_system_profile_repeated_and_bad_overrides(self):
        path = self._write(
            "[system]\nprofile = one\nprofile = two\n"
            "profile. = x\nprofile.bad = {bad\nprofile.good = 1\n"
        )
        self.assertEqual(cg.system_profile(path), "two")
        overrides = cg.system_profile_overrides(path)
        self.assertEqual(overrides["good"], 1)
        self.assertEqual(overrides["bad"], "{bad")

    def test_explore_value_helpers_handle_invalid_values(self):
        from perf.cfg import (
            explore_float_value,
            explore_int_value,
            permutations_value,
            resamples_value,
        )

        self.assertEqual(
            explore_int_value({"backend": {"explore": {"x": True}}}, "x", 3), 3
        )
        self.assertEqual(
            explore_float_value(
                {"backend": {"explore": {"time_budget": 2}}}, "time_budget"
            ),
            2.0,
        )
        self.assertEqual(
            explore_float_value(
                {"backend": {"explore": {"time_budget": 0}}}, "time_budget"
            ),
            0.0,
        )
        self.assertEqual(
            explore_float_value(
                {"backend": {"explore": {"time_budget": -1}}}, "time_budget", 5.0
            ),
            5.0,
        )
        self.assertEqual(
            explore_float_value(
                {"backend": {"explore": {"time_budget": True}}}, "time_budget", 5.0
            ),
            5.0,
        )
        with patch.object(cg, "perfconfig_scalar", return_value=2000):
            self.assertEqual(resamples_value("bad"), 2000)
            self.assertEqual(permutations_value("bad"), 2000)

    def test_system_profile_and_groupby_edge_cases(self):
        path = self._write("[system]\nprofile = {bad}\n")
        self.assertEqual(cg.system_profile(path), "{bad}")
        self.assertEqual(cg.system_profile("/does/not/exist"), None)
        path = self._write("[view]\ngroup-by = file, name\n")
        self.assertEqual(cg.groupby_default("view", path), ["file", "name"])
        path = self._write("[view]\ngroup-by = 1\n")
        self.assertEqual(cg.groupby_default("view", path), ["1"])
        path = self._write("[view]\nstat = median\n")
        self.assertEqual(cg.config_columns(path), [])
        self.assertEqual(cg.perfconfig_list("view", "stat", path=path), ["median"])

    def test_repeated_list_event_values_are_extended(self):
        path = self._write("[view]\nevent = [a, b]\nevent = [c]\n")
        self.assertEqual(cg.perfconfig_section("view", path)["event"], ["a", "b", "c"])

    def test_perfconfig_keys_unwraps_nested_lists(self):
        self.assertEqual(
            cg.perfconfig_keys("benchmark", "thread"),
            ("affinity", "priority", "numa"),
        )
        self.assertEqual(
            cg.perfconfig_keys("benchmark", "backend.explore"),
            ("steps", "states", "branches", "time_budget"),
        )

    def test_home_fallback_when_cwd_outside_home(self):
        real_is_file = Path.is_file

        def fake_is_file(self):
            if str(self) == "/tmp/.perfconfig":
                return False
            return real_is_file(self)

        with (
            tempfile.TemporaryDirectory() as home_tmp,
            tempfile.TemporaryDirectory() as out_tmp,
        ):
            home = Path(home_tmp)
            (home / ".perfconfig").write_text("[view]\nstat = homeonly\n")
            sub = Path(out_tmp) / "sub"
            sub.mkdir(parents=True)
            with (
                patch.object(cg.Path, "cwd", return_value=sub),
                patch.object(cg.Path, "home", return_value=home),
                patch.object(Path, "is_file", fake_is_file),
            ):
                self.assertEqual(cg._perfconfig_path(), home / ".perfconfig")
                self.assertEqual(cg.perfconfig_entries("view")["stat"], "homeonly")

    def test_duplicate_event_keys_merge_in_section(self):
        path = self._write("[view]\nevent = a\nevent = b\n")
        self.assertEqual(cg.perfconfig_section("view", path)["event"], ["a", "b"])

    def test_plot_config_from_namespace(self):
        from types import SimpleNamespace

        cfg = cg.plot_config(SimpleNamespace(logy=True))
        self.assertIs(cfg["logy"], True)
        self.assertEqual(cfg["figure.figsize"], (25, 20))

    def test_parse_value_shapes(self):
        self.assertEqual(cg.parse_value("{}"), {})
        self.assertEqual(cg.parse_value("[]"), [])
        self.assertEqual(cg.parse_value("(1, 2)"), (1, 2))
        self.assertEqual(cg.parse_value("(,)"), ())
        self.assertEqual(cg.parse_value("module://x"), "module://x")
        self.assertEqual(cg.parse_value("{a: 1, b: 2}"), {"a": 1, "b": 2})
        self.assertEqual(cg.parse_value("[[1, 2], [3]]"), [[1, 2], [3]])
        self.assertEqual(cg.parse_value("['a,b', c]"), ["a,b", "c"])
        self.assertEqual(cg.parse_value("'quoted'"), "quoted")
        self.assertEqual(cg.parse_value("null"), "null")
        self.assertIs(cg.parse_value("true"), True)
        self.assertEqual(cg.parse_value("0x10"), 16)
        self.assertEqual(cg._split_top_level("'a,b',c"), ["'a,b'", "c"])
        with self.assertRaises(ValueError):
            cg.parse_value("{bad}")

    def test_section_fallbacks_and_merges(self):
        path = self._write("[view]\nstat = {bad}\n")
        self.assertEqual(cg.perfconfig_section("view", path)["stat"], "{bad}")
        path = self._write("[view]\nstat = a\nstat = b\n")
        self.assertEqual(cg.perfconfig_section("view", path)["stat"], ["a", "b"])
        out = {}
        cg._set_section_key(out, "", 1)
        self.assertEqual(out, {})

    def test_perfconfig_list_and_event_default_branches(self):
        self.assertEqual(cg.perfconfig_list("view", "missing", default=["x"]), ["x"])
        path = self._write("[view]\nstat = 5\n")
        self.assertEqual(cg.perfconfig_list("view", "stat", path=path), [5])
        path = self._write("[other]\nx = 1\n")
        self.assertEqual(cg.event_defaults("view", path=path), [])
        with patch.object(cg, "perfconfig_value", return_value=5):
            self.assertEqual(cg.event_defaults("view"), [5])

    def test_explore_defaults_branches(self):
        path = self._write(
            "[benchmark]\nbackend.explore.time_budget = bad\n"
            "backend.explore.steps = nope\n"
        )
        defaults = cg.explore_defaults("benchmark", path=path)
        self.assertEqual(defaults["time_budget"], "bad")
        self.assertEqual(defaults["steps"], "nope")
        path = self._write("[benchmark]\nbackend.explore = 5\n")
        self.assertEqual(cg.explore_defaults("benchmark", path=path), {})
        path = self._write("[analyze]\nbackend.explore.steps = 7\n")
        self.assertEqual(cg.explore_defaults("analyze", path=path)["steps"], 7)
        path = self._write("[benchmark]\nbackend.explore.steps = 7\n")
        self.assertEqual(cg.explore_defaults("analyze", path=path), {})

    def test_installed_path_error_branches(self):
        with patch.object(cg.Path, "resolve", side_effect=OSError("denied")):
            self.assertIsNone(cg._installed_perfconfig_path())
        with patch.object(cg.sysconfig, "get_path", side_effect=RuntimeError("x")):
            self.assertIsNotNone(cg._installed_perfconfig_path())
        with patch.object(Path, "is_file", side_effect=OSError("denied")):
            self.assertIsNone(cg._installed_perfconfig_path())
            self.assertFalse(cg._same_path("a", "b"))
            files = []
            cg._add_config_file(files, "some/path")
            self.assertEqual(files, [])

    def test_native_value_parse_failure_returns_text(self):
        self.assertEqual(cg._native_value("[{bad}]"), "[{bad}]")

    def test_apply_perfconfig_skips_installed_self_and_managed(self):
        parser = argparse.ArgumentParser()
        parser.add_argument("--stat", default=None)
        parser.add_argument("target", nargs="*")
        installed = cg._installed_perfconfig_path()
        with patch.object(cg, "_perfconfig_path", return_value=installed):
            argv = cg.apply_perfconfig(parser, ["data/"], "view")
        self.assertEqual(argv, ["data/"])
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, ".perfconfig").write_text(
                "[view]\nstat = p50\n", encoding="utf-8"
            )
            with patch.object(cg.Path, "cwd", return_value=Path(tmp)):
                argv = cg.apply_perfconfig(
                    parser, ["--config=cfg.json", "data/"], "view"
                )
        self.assertEqual(argv, ["--stat=p50", "--config=cfg.json", "data/"])

    def test_apply_perfconfig_ignores_unsupported_file_keys(self):
        parser = argparse.ArgumentParser()
        parser.add_argument("target", nargs="*")
        path = self._write("[benchmark]\nexplore.steps = 16\n")
        self.assertEqual(
            cg.apply_perfconfig(parser, ["nop"], "benchmark", path), ["nop"]
        )
        path = self._write("[benchmark]\nconfig.dcache = hot\n")
        self.assertEqual(
            cg.apply_perfconfig(parser, ["nop"], "benchmark", path), ["nop"]
        )


class TestConfigFileLoader(unittest.TestCase):
    def _write(self, text, suffix=".perfconfig"):
        handle = tempfile.NamedTemporaryFile(
            "w", suffix=suffix, delete=False, encoding="utf-8"
        )
        with handle:
            handle.write(text)
        self.addCleanup(os.unlink, handle.name)
        return handle.name

    def test_parse_override_value_tries_json_first(self):
        self.assertIsNone(cg.parse_override_value("null"))
        self.assertEqual(cg.parse_override_value('"quoted"'), "quoted")
        self.assertEqual(cg.parse_override_value('["a", "b"]'), ["a", "b"])
        self.assertEqual(cg.parse_override_value("cold,hot"), ["cold", "hot"])
        self.assertEqual(cg.parse_override_value("hit_rate:100"), {"hit_rate": 100})
        self.assertEqual(cg.parse_override_value("0x10"), 16)
        self.assertEqual(cg.parse_override_value("{a: 1}"), {"a": 1})

    def test_load_json_inline_stdin_and_ini(self):
        path = self._write('{"dcache": "cold"}', ".json")
        self.assertEqual(cg.load_config_file(path, "benchmark"), {"dcache": "cold"})
        self.assertEqual(
            cg.load_config_file('{"dcache":"warm"}', "benchmark"), {"dcache": "warm"}
        )
        with patch.object(cg.sys, "stdin", io.StringIO('{"dcache": "hot"}')):
            self.assertEqual(cg.load_config_file("-", "benchmark"), {"dcache": "hot"})
        ini = self._write("[benchmark]\ndcache = cold\nmode = latency\n")
        self.assertEqual(
            cg.load_config_file(ini, "benchmark", ini_omit=("mode",)),
            {"dcache": "cold"},
        )
        plot = self._write("[plot]\nstyle = dark_background\naxes.grid = false\n")
        self.assertEqual(
            cg.load_config_file(plot, "plot"),
            {"style": "dark_background", "axes": {"grid": False}},
        )
        sniff = self._write('{"style": "dark_background"}', ".txt")
        self.assertEqual(
            cg.load_config_file(sniff, "plot"), {"style": "dark_background"}
        )

    def test_load_errors_and_file_cache(self):
        with self.assertRaises(ValueError) as ctx:
            cg.load_config_file("/nonexistent/config.json")
        self.assertIn("cannot read --config", str(ctx.exception))
        bad_json = self._write("{bad", ".json")
        with self.assertRaises(ValueError) as ctx:
            cg.load_config_file(bad_json)
        self.assertIn("invalid JSON in --config", str(ctx.exception))
        non_object = self._write("[1, 2]", ".json")
        with self.assertRaises(ValueError) as ctx:
            cg.load_config_file(non_object)
        self.assertIn("JSON object", str(ctx.exception))
        bad_ini = self._write("[benchmark\nnope\n")
        with self.assertRaises(ValueError) as ctx:
            cg.load_config_file(bad_ini, "benchmark")
        self.assertIn("invalid perfconfig in --config", str(ctx.exception))
        missing_section = self._write("[plot]\nlogx = false\n")
        with self.assertRaises(ValueError) as ctx:
            cg.load_config_file(missing_section, "benchmark")
        self.assertIn("missing [benchmark] section", str(ctx.exception))
        cached = self._write('{"dcache": "cold"}', ".json")
        before = cg._config_file_cached.cache_info().hits
        cg.load_config_file(cached, "benchmark")
        cg.load_config_file(cached, "benchmark")
        self.assertGreater(cg._config_file_cached.cache_info().hits, before)
