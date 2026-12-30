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
import os
import sys
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import matplotlib.pyplot as plt
import pandas as pd
from matplotlib.collections import LineCollection
from matplotlib.lines import Line2D

import perf

pl = importlib.import_module("perf.plot")
_data = importlib.import_module("perf.data")


class TestChartRegistry(unittest.TestCase):
    def setUp(self):
        pl._ensure_backend("Agg")
        patcher = patch.object(pl, "_ensure_backend", return_value="Agg")
        patcher.start()
        self.addCleanup(patcher.stop)

    def _df(self):
        return pd.DataFrame(
            {
                "name": ["a", "a", "b", "b"],
                "samples": [0, 1, 0, 1],
                "cycles": [10, 20, 30, 40],
            }
        )

    def test_known_charts_registered(self):
        for name in (
            "ecdf",
            "scatter",
            "line",
            "hist",
            "kde",
            "box",
            "violin",
            "strip",
            "swarm",
            "bar",
            "point",
            "boxen",
            "rug",
            "cfg",
        ):
            self.assertIn(name, pl._CHART)
        self.assertEqual(len(pl._CHART), 14)

    def test_all_charts_execute(self):

        df = self._df()
        for name in pl._CHART:
            with self.subTest(chart=name):
                try:
                    with patch("perf.plot._plt.show"):
                        pl._CHART[name](df, "cycles")
                except TypeError as e:
                    self.fail(f"chart {name!r} raised TypeError: {e}")
                finally:
                    plt.close("all")

    def test_split_groups(self):
        self.assertEqual(pl._split_groups(None, ["ecdf"]), [["ecdf"]])
        self.assertEqual(pl._split_groups("line", ["ecdf"]), [["line"]])
        self.assertEqual(
            pl._split_groups("line,scatter", ["ecdf"]), [["line", "scatter"]]
        )
        self.assertEqual(
            pl._split_groups(["line,scatter"], ["ecdf"]), [["line", "scatter"]]
        )
        self.assertEqual(
            pl._split_groups(["line", "scatter"], ["ecdf"]), [["line"], ["scatter"]]
        )
        self.assertEqual(
            pl._split_groups(["cycles,instructions"], ["x"]),
            [["cycles", "instructions"]],
        )
        self.assertEqual(
            pl._split_groups(["cycles", "instructions"], ["x"]),
            [["cycles"], ["instructions"]],
        )

    def test_split_type_rows_generic(self):
        self.assertEqual(pl._split_type_rows(None, ["ecdf"]), [[["ecdf"]]])
        self.assertEqual(pl._split_type_rows("ecdf", ["x"]), [[["ecdf"]]])
        self.assertEqual(
            pl._split_type_rows(["ecdf", "hist"]), [[["ecdf"]], [["hist"]]]
        )
        self.assertEqual(pl._split_type_rows(["ecdf,hist"]), [[["ecdf"], ["hist"]]])
        self.assertEqual(pl._split_type_rows("ecdf,hist"), [[["ecdf"], ["hist"]]])
        self.assertEqual(pl._split_type_rows(["ecdf+hist"]), [[["ecdf", "hist"]]])
        self.assertEqual(pl._split_type_rows("ecdf+hist"), [[["ecdf", "hist"]]])
        self.assertEqual(
            pl._split_type_rows(["ecdf+hist+line", "bar"]),
            [[["ecdf", "hist", "line"]], [["bar"]]],
        )
        self.assertEqual(
            pl._split_type_rows(["ecdf+hist,bar"]),
            [[["ecdf", "hist"], ["bar"]]],
        )
        self.assertEqual(pl._split_type_rows(["ecdf;hist"]), [[["ecdf"]], [["hist"]]])
        self.assertEqual(pl._split_type_rows("ecdf;hist"), [[["ecdf"]], [["hist"]]])
        self.assertEqual(pl._split_type_rows(["ECDF + Hist"]), [[["ecdf", "hist"]]])
        self.assertEqual(
            pl._split_type_rows([[["ecdf", "hist"]], [["bar"]]]),
            [[["ecdf", "hist"]], [["bar"]]],
        )

    def test_expand_type_rows_auto(self):
        df = pd.DataFrame({"cycles": [1.0]})
        rows = pl._expand_type_rows([[["auto"]]], df)
        self.assertEqual(rows, [[["ecdf"]]])
        rows = pl._expand_type_rows([[["auto", "hist"]]], df)
        self.assertEqual(rows, [[["ecdf", "hist"]]])

    def test_type_rows_labels_and_paths(self):
        self.assertEqual(pl._type_rows_label([[["ecdf"]]]), "ecdf")
        self.assertEqual(pl._type_rows_label([[["ecdf"], ["hist"]]]), "ecdf,hist")
        self.assertEqual(pl._type_rows_label([[["ecdf", "hist"]]]), "ecdf+hist")
        self.assertEqual(
            pl._type_rows_label([[["ecdf", "hist", "line"]], [["bar"]]]),
            "ecdf+hist+line_bar",
        )
        path = pl._resolve_metric_path("/tmp/o.png", [[["ecdf"]], [["hist"]]])
        self.assertEqual(str(path), "/tmp/o.png")
        path = pl._resolve_metric_path("/tmp/plots", [[["ecdf"]]])
        self.assertEqual(str(path), "/tmp/plots/ecdf.png")

    def test_split_type_rows_edge_cases(self):
        self.assertEqual(pl._split_type_rows(None, ["ecdf"]), [[["ecdf"]]])
        self.assertEqual(pl._split_type_rows([], ["ecdf"]), [[["ecdf"]]])
        self.assertEqual(pl._split_type_rows([None], ["ecdf"]), [[["ecdf"]]])
        self.assertEqual(pl._split_type_rows(5, ["ecdf"]), [[["5"]]])
        self.assertEqual(
            pl._split_type_rows([["ecdf;hist", "bar"]]),
            [[["ecdf"]], [["hist"], ["bar"]]],
        )
        self.assertEqual(
            pl._split_type_rows([[None, "ecdf", 5]]),
            [[["ecdf"], ["5"]]],
        )
        self.assertEqual(pl._split_type_rows([[["ecdf+hist"]]]), [[["ecdf", "hist"]]])
        self.assertEqual(pl._split_type_rows([[["ecdf", None, ""]]]), [[["ecdf"]]])
        self.assertEqual(pl._split_type_rows([["ecdf,hist"]]), [[["ecdf"], ["hist"]]])
        self.assertEqual(pl._split_type_rows([[[]]], ["ecdf"]), [[["ecdf"]]])
        self.assertEqual(pl._split_type_rows(";,+", ["ecdf"]), [[["ecdf"]]])

    def test_expand_type_rows_empty(self):
        df = pd.DataFrame({"cycles": [1.0]})
        self.assertEqual(pl._expand_type_rows([], df), [])
        self.assertEqual(pl._expand_type_rows([[[]]], df), [])
        self.assertEqual(
            pl._expand_type_rows([[["auto"]], [["hist"]]], df),
            [[["ecdf"]], [["hist"]]],
        )

    def test_has_auto_and_flow_only_robust(self):
        self.assertTrue(pl._has_auto_rows([[["auto"]]]))
        self.assertTrue(pl._has_auto_rows([["auto"]]))
        self.assertTrue(pl._has_auto_rows(["auto"]))
        self.assertTrue(pl._has_auto_rows("auto"))
        self.assertFalse(pl._has_auto_rows([[["ecdf"]]]))
        self.assertFalse(pl._has_auto_rows([]))
        self.assertFalse(pl._has_auto_rows(None))
        self.assertTrue(pl._flow_only_rows([[["cfg"]]]))
        self.assertTrue(pl._flow_only_rows([["cfg"]]))
        self.assertTrue(pl._flow_only_rows(["cfg"]))
        self.assertFalse(pl._flow_only_rows([[["cfg", "ecdf"]]]))
        self.assertFalse(pl._flow_only_rows([]))
        self.assertFalse(pl._flow_only_rows(None))
        self.assertFalse(pl._flow_only_rows([[[]]]))

    def test_split_type_rows_mixed_inputs(self):
        self.assertEqual(
            pl._split_type_rows(("ecdf", "hist")), [[["ecdf"]], [["hist"]]]
        )
        self.assertEqual(pl._split_type_rows([None, "hist"]), [[["hist"]]])
        self.assertEqual(pl._split_type_rows([5]), [[["5"]]])
        self.assertEqual(pl._split_type_rows(7), [[["7"]]])
        self.assertEqual(
            pl._split_type_rows([[[None, "", "ecdf+hist"]]]),
            [[["ecdf", "hist"]]],
        )
        self.assertEqual(pl._split_type_rows([[[]]], ["ecdf"]), [[["ecdf"]]])
        self.assertEqual(pl._split_type_rows(["a", "b"]), [[["a"]], [["b"]]])

    def test_split_type_rows_mixed_two_level_lists(self):
        self.assertEqual(
            pl._split_type_rows([[["ecdf"], "hist"]]),
            [[["ecdf"], ["hist"]]],
        )
        self.assertEqual(pl._split_type_rows([[[], "hist"]]), [[["hist"]]])
        self.assertEqual(
            pl._split_type_rows([[None, ["ecdf"], "hist;bar"]]),
            [[["ecdf"], ["hist"]], [["bar"]]],
        )
        self.assertEqual(
            pl._split_type_rows(";ecdf;;hist;"),
            [[["ecdf"]], [["hist"]]],
        )

    def test_split_type_rows_flaky_three_level_detection(self):
        class FlakyList(list):
            calls = 0

            def __iter__(self):
                type(self).calls += 1
                if type(self).calls == 1:
                    raise RuntimeError("boom")
                return super().__iter__()

        rows = pl._split_type_rows(FlakyList(["ecdf", "hist"]))
        self.assertEqual(rows, [[["ecdf"]], [["hist"]]])

    def test_grid_for_explicit_bad_inputs(self):
        self.assertEqual(pl._grid_for_explicit(0, 2, "/tmp/o.png")[:2], (1, 1))
        self.assertEqual(pl._grid_for_explicit(2, 0, "/tmp/o.png")[:2], (1, 1))
        with patch.object(pl, "_available_inches", return_value=(0.0, 0.0)):
            rows, cols, w, h = pl._grid_for_explicit(2, 2, None)
        self.assertEqual((rows, cols), (2, 2))
        self.assertGreater(w, 0)
        self.assertGreater(h, 0)

    def test_grid_for_explicit(self):
        rows, cols, w, h = pl._grid_for_explicit(1, 1, "/tmp/o.png")
        self.assertEqual((rows, cols), (1, 1))
        rows, cols, w, h = pl._grid_for_explicit(2, 1, "/tmp/o.png")
        self.assertEqual((rows, cols), (2, 1))
        rows, cols, w, h = pl._grid_for_explicit(1, 4, "/tmp/o.png")
        self.assertEqual((rows, cols), (1, 4))
        self.assertGreater(w, 0)
        self.assertGreater(h, 0)

    def test_grid_for_explicit_inline_reflows_rows(self):
        with patch.object(pl, "_is_notebook_backend", return_value=True):
            self.assertEqual(pl._grid_for_explicit(2, 1, None)[:2], (1, 2))
            self.assertEqual(pl._grid_for_explicit(4, 1, None)[:2], (2, 2))
            self.assertEqual(pl._grid_for_explicit(1, 4, None)[:2], (2, 2))
            self.assertEqual(pl._grid_for_explicit(1, 1, None)[:2], (1, 1))
            with patch.object(pl, "_figsize", return_value=(25.0, 20.0)):
                rows, cols, width, height = pl._grid_for_explicit(1, 1, None)
            self.assertEqual((rows, cols), (1, 1))
            self.assertLessEqual(width, pl._NOTEBOOK_MAX_WIDTH_IN + 1e-9)
            self.assertLessEqual(height, 8.0 + 1e-9)

    @patch("perf.plot._plt.show")
    def test_comma_types_overlay_same_chart(self, mock_show):

        df = self._df()
        try:
            pl.plot(df, ["line+scatter"], ["cycles"])
            fig = plt.gcf()
            self.assertEqual(len(fig.axes), 1)
            self.assertEqual(fig.axes[0].get_title(), "")
            self.assertEqual(fig.axes[0].get_ylabel(), "cycles")
            mock_show.assert_called_once()
        finally:
            plt.close("all")

    @patch("perf.plot._plt.show")
    def test_expression_and_alias_events_are_evaluated(self, _mock_show):
        df = pd.DataFrame(
            {
                "name": ["a", "a", "b", "b"],
                "samples": [0, 1, 0, 1],
                "cycles": [10.0, 20.0, 30.0, 40.0],
                "instructions": [5.0, 5.0, 10.0, 10.0],
            }
        )
        try:
            pl.plot(df, ["line"], ["cycles/instructions"], groupby=["name"])
            self.assertEqual(plt.gcf().axes[0].get_ylabel(), "cycles/instructions")
            plt.close("all")
            pl.plot(df, ["line"], ["@ipc"], groupby=["name"])
            self.assertEqual(plt.gcf().axes[0].get_ylabel(), "(instructions/cycles)")
            plt.close("all")
            with self.assertRaisesRegex(KeyError, "not found in data"):
                pl.plot(df, ["line"], ["missing/operations"], groupby=["name"])
        finally:
            plt.close("all")

    def test_ragged_rows_hide_extra_axes(self):

        df = pd.DataFrame({"name": ["a"] * 8, "cycles": list(range(8))})
        try:
            with patch("perf.plot._plt.show"):
                pl.plot(df, ["ecdf,hist", "bar"], ["cycles"], groupby=["name"])
            fig = plt.gcf()
            visible = [ax for ax in fig.axes if ax.get_visible()]
            hidden = [ax for ax in fig.axes if not ax.get_visible()]
            self.assertEqual(len(visible), 3)
            self.assertEqual(len(hidden), 1)
        finally:
            plt.close("all")

    def test_mixed_cfg_and_metric_rows(self):
        from pathlib import Path as _Path

        df = pd.DataFrame(
            {
                "address": [0x1000, 0x1002, 0x1004],
                "size": [2, 2, 1],
                "encoding": ["81 f9 01 00 00 00", "75 fc", "c3"],
                "assembly-intel": ["cmp eax, 1", "jne .L1000", "ret"],
                "cycles": [1.0, 2.0, 3.0],
                "name": ["a", "a", "a"],
            }
        )
        with tempfile.TemporaryDirectory() as tmp:
            out = _Path(tmp) / "plots"
            saved = pl.plot(df, ["cfg", "ecdf"], ["cycles"], output=str(out))
            self.assertEqual(len(saved), 2)
            self.assertTrue(all(_Path(s).is_file() for s in saved))

    def test_mixed_cfg_and_metric_single_file_does_not_collide(self):
        from pathlib import Path as _Path

        df = pd.DataFrame(
            {
                "address": [0x1000, 0x1002, 0x1004],
                "size": [2, 2, 1],
                "encoding": ["81 f9 01 00 00 00", "75 fc", "c3"],
                "assembly-intel": ["cmp eax, 1", "jne .L1000", "ret"],
                "cycles": [1.0, 2.0, 3.0],
                "name": ["a", "a", "a"],
            }
        )
        with tempfile.TemporaryDirectory() as tmp:
            out = _Path(tmp) / "o.png"
            saved = pl.plot(df, ["cfg", "ecdf"], ["cycles"], output=str(out))
            self.assertEqual(
                [str(_Path(s).name) for s in saved], ["o_cfg.png", "o.png"]
            )
            self.assertTrue(all(_Path(s).is_file() for s in saved))
            self.assertGreater(out.stat().st_size, 0)

    def test_resolve_flow_path(self):
        self.assertIsNone(pl._resolve_flow_path(None, [[["cfg"]]]))
        self.assertEqual(pl._resolve_flow_path("/tmp/o.png", [[["cfg"]]]), "/tmp/o.png")
        self.assertEqual(
            str(pl._resolve_flow_path("/tmp/o.png", [[["cfg"]], [["ecdf"]]])),
            "/tmp/o_cfg.png",
        )
        self.assertEqual(
            str(pl._resolve_flow_path("/tmp/plots", [[["cfg"]], [["ecdf"]]])),
            "/tmp/plots",
        )

    def test_split_type_rows_semi_with_lists(self):
        self.assertEqual(
            pl._split_type_rows([[["ecdf"], "hist;bar"]]),
            [[["ecdf"], ["hist"]], [["bar"]]],
        )
        self.assertEqual(pl._split_type_rows([[[None, ""]]], ["ecdf"]), [[["ecdf"]]])
        self.assertEqual(pl._split_type_rows([None, 0]), [[["0"]]])

    def test_grid_for_explicit_scales_to_terminal(self):

        orig_tty = sys.stdout.isatty
        orig_tsize = os.get_terminal_size
        sys.stdout.isatty = lambda: True
        os.get_terminal_size = lambda *a, **k: os.terminal_size((80, 24))
        try:
            rows, cols, w, h = pl._grid_for_explicit(2, 3, None)
            self.assertEqual((rows, cols), (2, 3))
            self.assertGreater(w, 0)
            self.assertGreater(h, 0)
            avail_w = 80 * pl._TERMINAL_CELL_W / 100.0 * pl._SCREEN_MARGIN
            avail_h = 24 * pl._TERMINAL_CELL_H / 100.0 * pl._SCREEN_MARGIN
            self.assertLessEqual(cols * w, avail_w + 1e-9)
            self.assertLessEqual(rows * h, avail_h + 1e-9)
            rows, cols, w, h = pl._grid_for_explicit(1, 1, None)
            self.assertEqual((rows, cols), (1, 1))
            self.assertLessEqual(w, avail_w + 1e-9)
            self.assertLessEqual(h, avail_h + 1e-9)
        finally:
            sys.stdout.isatty = orig_tty
            os.get_terminal_size = orig_tsize

    def test_cfg_cannot_overlay_with_other_types(self):
        df = pd.DataFrame({"cycles": [1.0]})
        with self.assertRaisesRegex(ValueError, "cannot be combined"):
            pl.plot(df, ["cfg+ecdf"], ["cycles"])

    def test_unknown_chart_with_plus_reports_available(self):
        df = self._df()
        with self.assertRaises(KeyError) as ctx:
            pl.plot(df, ["ecdf+bogus"], ["cycles"])
        self.assertIn("bogus", ctx.exception.args[0])
        self.assertIn("available plot types", ctx.exception.args[0])

    def test_type_rows_output_single_file(self):
        from pathlib import Path as _Path

        df = pd.DataFrame({"name": ["a"] * 8, "cycles": list(range(8))})
        with tempfile.TemporaryDirectory() as tmp:
            out = _Path(tmp) / "o.png"
            saved = pl.plot(df, ["ecdf", "hist"], ["cycles"], output=str(out))
            self.assertEqual(saved, [str(out)])
            self.assertTrue(out.is_file())
            out_dir = _Path(tmp) / "plots"
            saved = pl.plot(df, ["ecdf+hist,bar"], ["cycles"], output=str(out_dir))
            self.assertEqual(len(saved), 1)
            self.assertTrue(_Path(saved[0]).is_file())

    @patch("perf.plot._plt.show")
    def test_plus_types_overlay_same_chart(self, mock_show):

        df = self._df()
        try:
            pl.plot(df, ["line+scatter"], ["cycles"])
            fig = plt.gcf()
            self.assertEqual(len(fig.axes), 1)
            mock_show.assert_called_once()
        finally:
            plt.close("all")

    @patch("perf.plot._plt.show")
    def test_comma_types_same_row_separate_axes(self, mock_show):

        df = self._df()
        try:
            pl.plot(df, ["line,scatter"], ["cycles"])
            fig = plt.gcf()
            visible = [ax for ax in fig.axes if ax.get_visible()]
            self.assertEqual(len(visible), 2)
            mock_show.assert_called_once()
        finally:
            plt.close("all")

    @patch("perf.plot._plt.show")
    def test_repeated_types_make_new_rows(self, mock_show):

        df = self._df()
        try:
            pl.plot(df, ["line", "scatter"], ["cycles"])
            fig = plt.gcf()
            visible = [ax for ax in fig.axes if ax.get_visible()]
            self.assertEqual(len(visible), 2)
            self.assertEqual(fig.axes[0].get_subplotspec().rowspan.start, 0)
            self.assertEqual(fig.axes[1].get_subplotspec().rowspan.start, 1)
            mock_show.assert_called_once()
        finally:
            plt.close("all")

    @patch("perf.plot._plt.show")
    def test_mixed_overlay_and_columns_in_one_row(self, mock_show):

        df = pd.DataFrame(
            {"name": ["a"] * 20, "cycles": list(range(20))},
        )
        try:
            pl.plot(df, ["ecdf+hist,bar"], ["cycles"], groupby=["name"])
            fig = plt.gcf()
            visible = [ax for ax in fig.axes if ax.get_visible()]
            self.assertEqual(len(fig.axes), 3)
            self.assertEqual(len(visible), 3)
            mock_show.assert_called_once()
        finally:
            plt.close("all")

    @patch("perf.plot._plt.show")
    def test_overlay_three_types_single_row(self, mock_show):

        df = self._df()
        try:
            pl.plot(df, ["ecdf+hist+line"], ["cycles"])
            fig = plt.gcf()
            self.assertEqual(len(fig.axes), 2)
            mock_show.assert_called_once()
        finally:
            plt.close("all")

    @patch("perf.plot._plt.show")
    def test_ecdf_hist_overlay_uses_secondary_axis(self, mock_show):

        df = pd.DataFrame(
            {
                "name": ["a"] * 20,
                "cycles": list(range(20)),
            }
        )
        for chart_types in ("hist+ecdf", "ecdf+hist"):
            with self.subTest(types=chart_types):
                try:
                    pl.plot(df, [chart_types], ["cycles"], groupby=["name"])
                    fig = plt.gcf()
                    self.assertEqual(len(fig.axes), 2)
                    primary, secondary = fig.axes
                    self.assertTrue(primary.collections or primary.lines)
                    self.assertFalse(primary.get_legend())
                    self.assertTrue(secondary.lines)
                    self.assertEqual(secondary.get_ylabel(), "ECDF")
                    self.assertEqual(secondary.get_ylim(), (0, 1.02))
                    self.assertEqual(len(fig.legends), 1)
                    labels = [text.get_text() for text in fig.legends[0].get_texts()]
                    self.assertEqual(labels, ["a"])
                finally:
                    plt.close("all")

    def test_ecdf_axis_helpers(self):
        self.assertTrue(pl._needs_ecdf_axis(["hist", "ecdf"]))
        self.assertTrue(pl._needs_ecdf_axis(["ECDF", "KDE"]))
        self.assertFalse(pl._needs_ecdf_axis(["ecdf"]))
        self.assertFalse(pl._needs_ecdf_axis(["hist"]))
        self.assertFalse(pl._needs_ecdf_axis(["hist", "kde"]))

        try:
            _fig, ax = plt.subplots()
            secondary = pl._ecdf_axis(ax)
            try:
                self.assertEqual(secondary.get_ylabel(), "ECDF")
                self.assertEqual(secondary.get_ylim(), (0, 1.02))
            finally:
                plt.close("all")
        finally:
            plt.close("all")

    @patch("perf.plot._plt.show")
    def test_ecdf_median_dotted_lines(self, mock_show):

        df = pd.DataFrame(
            {
                "name": ["a"] * 4 + ["b"] * 4,
                "cycles": [1.0, 2.0, 3.0, 4.0, 10.0, 20.0, 30.0, 40.0],
            }
        )
        try:
            pl.plot(df, ["ecdf"], ["cycles"], groupby=["name"])
            ax = plt.gcf().axes[0]
            dotted = [line for line in ax.lines if line.get_linestyle() == ":"]
            self.assertEqual(len(dotted), 6)
            values = sorted(float(line.get_xdata()[0]) for line in dotted)
            self.assertEqual(values, [1.0, 2.5, 4.0, 10.0, 25.0, 40.0])
            labels = sorted(
                float(text.get_text()) for text in ax.texts if text.get_text()
            )
            self.assertEqual(labels, [1.0, 2.5, 4.0, 10.0, 25.0, 40.0])
            for text in ax.texts:
                self.assertEqual(text.get_position()[1], 1.0)
                self.assertEqual(text.get_va(), "bottom")
        finally:
            plt.close("all")

    @patch("perf.plot._plt.show")
    def test_ecdf_median_skips_nonpositive_values_on_logx(self, mock_show):
        df = pd.DataFrame({"cycles": [0.0, 1.0, 2.0, 3.0, 10.0]})
        for chart_types in (["ecdf"], ["hist+ecdf"]):
            with self.subTest(types=chart_types):
                try:
                    pl.plot(
                        df, chart_types, ["cycles"], groupby=[], config={"logx": True}
                    )
                    fig = plt.gcf()
                    self.assertEqual(fig.axes[0].get_xscale(), "log")
                    for ax in fig.axes:
                        labels = [text.get_text() for text in ax.texts]
                        self.assertNotIn("0", labels)
                    fig.canvas.draw()
                    width = fig.get_tightbbox(fig.canvas.get_renderer()).width
                    self.assertLess(width, fig.get_size_inches()[0] * fig.dpi * 2)
                finally:
                    plt.close("all")

    @patch("perf.plot._plt.show")
    def test_ecdf_median_without_groups(self, mock_show):

        df = pd.DataFrame({"cycles": [1.0, 2.0, 3.0, 4.0]})
        try:
            pl.plot(df, ["ecdf"], ["cycles"], groupby=[])
            ax = plt.gcf().axes[0]
            dotted = [line for line in ax.lines if line.get_linestyle() == ":"]
            self.assertEqual(len(dotted), 3)
            self.assertEqual(
                sorted(float(line.get_xdata()[0]) for line in dotted),
                [1.0, 2.5, 4.0],
            )
            self.assertEqual(
                sorted(text.get_text() for text in ax.texts),
                ["1", "2.5", "4"],
            )
            for text in ax.texts:
                self.assertEqual(text.get_position()[1], 1.0)
                self.assertEqual(text.get_va(), "bottom")
        finally:
            plt.close("all")

    def test_ecdf_median_helpers_handle_empty(self):

        try:
            _fig, ax = plt.subplots()
            pl._ecdf_median_line(ax, float("nan"))
            pl._ecdf_median_line(ax, "bad")
            pl._ecdf_medians(pd.DataFrame({"cycles": [1.0]}), "missing", ax)
            pl._ecdf_medians(
                pd.DataFrame({"name": ["a"], "cycles": [1.0]}),
                "cycles",
                ax,
                group="name",
                palette=["black"],
            )
            self.assertEqual(len(ax.lines), 1)
            self.assertAlmostEqual(float(ax.lines[0].get_xdata()[0]), 1.0)
        finally:
            plt.close("all")

    def test_ecdf_median_helper_errors_are_ignored(self):

        class _BadAx:
            def axvline(self, *args, **kwargs):
                raise RuntimeError("boom")

        class _BadLabelAx:
            def axvline(self, *args, **kwargs):
                return None

            def text(self, *args, **kwargs):
                raise RuntimeError("boom")

            def get_xaxis_transform(self):
                return None

        pl._ecdf_median_line(_BadAx(), 1.0)
        pl._ecdf_median_line(_BadLabelAx(), 1.0)
        with patch.object(pl.pd, "to_numeric", side_effect=RuntimeError("boom")):
            pl._ecdf_medians(pd.DataFrame({"cycles": [1.0]}), "cycles", None)
        try:
            _fig, ax = plt.subplots()
            with patch.object(pl.pd, "unique", side_effect=RuntimeError("boom")):
                pl._ecdf_medians(
                    pd.DataFrame({"name": ["a"], "cycles": [1.0]}),
                    "cycles",
                    ax,
                    group="name",
                )
            self.assertEqual(len(ax.lines), 0)
        finally:
            plt.close("all")

    def test_ecdf_stat_lines_dedupes_equal_stats(self):

        class _Ax:
            def __init__(self):
                self.lines = []
                self.texts = []

            def axvline(self, value, **kwargs):
                self.lines.append(value)

            def text(self, *args, **kwargs):
                self.texts.append(args)

            def get_xaxis_transform(self):
                return None

        ax = _Ax()
        pl._ecdf_stat_lines(ax, [1.0, 1.0, float("nan"), float("inf"), "bad", 2.5])
        self.assertEqual(ax.lines, [1.0, 2.5])
        self.assertEqual([text[2] for text in ax.texts], ["1", "2.5"])
        ax = _Ax()
        pl._ecdf_stat_lines(ax, pl._ecdf_series_stats(pd.Series([3.0, 3.0, 3.0])))
        self.assertEqual(ax.lines, [3.0])

    @patch("perf.plot._plt.show")
    def test_ecdf_chart_accepts_direct_hue(self, mock_show):

        df = pd.DataFrame(
            {"name": ["a", "a", "b", "b"], "cycles": [1.0, 2.0, 10.0, 20.0]}
        )
        try:
            pl._CHART["ecdf"](df, "cycles", hue="name")
            ax = plt.gcf().axes[0]
            dotted = [line for line in ax.lines if line.get_linestyle() == ":"]
            self.assertEqual(len(dotted), 6)
        finally:
            plt.close("all")

    @patch("perf.plot._plt.show")
    def test_single_ecdf_has_no_secondary_axis(self, mock_show):

        df = pd.DataFrame({"name": ["a"] * 20, "cycles": list(range(20))})
        for chart_types in (["ecdf"], ["hist"], ["kde"]):
            with self.subTest(types=chart_types):
                try:
                    pl.plot(df, chart_types, ["cycles"], groupby=["name"])
                    fig = plt.gcf()
                    self.assertEqual(len(fig.axes), 1)
                finally:
                    plt.close("all")

    def test_unknown_chart_lists_available(self):
        df = self._df()
        with self.assertRaises(KeyError) as ctx:
            pl.plot(df, ["bogus"], ["cycles"])
        msg = ctx.exception.args[0]
        for name in pl._CHART:
            self.assertIn(name, msg)
        self.assertIn("auto", msg)
        self.assertIn("requires address, size, and assembly", msg)
        self.assertIn("requires a metric column", msg)

    def test_auto_type_uses_ecdf_for_samples(self):
        self.assertEqual(pl._auto_types(self._df()), ["ecdf"])

    def test_auto_type_uses_line_for_an_xaxis_sweep(self):
        df = self._df().assign(rsi=[1, 2, 3, 4])
        self.assertEqual(pl._auto_types(df, "rsi"), ["line"])

    def test_auto_type_uses_cfg_for_analyze_rows(self):
        df = pd.DataFrame(
            {
                "index": [0, 1],
                "address": [0x1000, 0x1002],
                "size": [2, 1],
                "encoding": ["90 90", "c3"],
                "assembly-intel": ["nop", "ret"],
                "latency": [1.0, 1.0],
            }
        )
        self.assertEqual(pl._auto_types(df), ["cfg"])

    def test_auto_type_requires_complete_cfg_columns(self):
        self.assertEqual(
            pl._auto_types(pd.DataFrame({"assembly-intel": ["nop", "ret"]})),
            ["ecdf"],
        )
        df = pd.DataFrame(
            {
                "address": [0x1000, 0x1002],
                "size": [2, 1],
                "assembly-intel-flow": ["nop", "ret"],
            }
        )
        self.assertEqual(pl._auto_types(df), ["ecdf"])
        df = pd.DataFrame(
            {
                "address": [0x1000, 0x1002],
                "size": [2, 1],
                "assembly-intel": ["nop", "ret"],
            }
        )
        self.assertEqual(pl._auto_types(df), ["cfg"])
        encoded = pd.DataFrame(
            {
                "encoding": ["f3 0f 1e fa", "c3"],
                "size": [4, 1],
                "assembly-intel": ["endbr64", "ret"],
            }
        )
        self.assertEqual(pl._auto_types(encoded), ["ecdf"])
        encoded["address"] = [0x1000, 0x1004]
        self.assertEqual(pl._auto_types(encoded), ["cfg"])

    def test_auto_type_uses_cfg_for_a_flow_graph(self):
        df = pd.DataFrame({"cycles": [1.0]})
        df.attrs["flow_graph"] = {"nodes": [], "edges": [], "entry": None}
        self.assertEqual(pl._auto_types(df), ["cfg"])

    @patch("perf.plot._plt.show")
    def test_auto_chart_is_resolved_before_drawing(self, mock_show):

        df = self._df()
        seen = []

        def fake_ecdf(_df, _event, **_kw):
            seen.append("ecdf")

        try:
            with patch.dict(pl._CHART, {"ecdf": fake_ecdf}):
                pl.plot(df, ["auto"], ["cycles"])
        finally:
            plt.close("all")
        self.assertEqual(seen, ["ecdf"])
        mock_show.assert_called_once()

    def test_auto_backend_falls_back_to_ascii_for_plain_output(self):
        df = pd.DataFrame({"cycles": [1.0]})

        def backend(name=None):
            return "Agg" if name in (None, "auto") else "module://mpl_ascii"

        with (
            patch.object(pl, "_ensure_backend", side_effect=backend),
            patch.object(pl, "_module_available", return_value=True),
            patch.object(pl, "_plot_flow_groups", return_value=["ascii"]) as flow,
        ):
            saved = pl.plot(df, ["cfg"], config={"backend": "auto"})
        self.assertEqual(saved, ["ascii"])
        self.assertTrue(flow.call_args.args[3])

    def test_auto_backend_falls_back_to_ascii_text_without_the_module(self):
        df = pd.DataFrame({"cycles": [1.0]})
        with (
            patch.object(pl, "_ensure_backend", return_value="Agg"),
            patch.object(pl, "_module_available", return_value=False),
            patch.object(pl, "_plot_flow_groups", return_value=[]) as flow,
        ):
            pl.plot(df, ["cfg"], config={"backend": "auto"})
        self.assertFalse(flow.call_args.args[3])

    def test_agg_backend_detection(self):
        self.assertTrue(pl._is_agg_backend("Agg"))
        self.assertTrue(pl._is_agg_backend("module://matplotlib.backends.backend_agg"))
        self.assertFalse(pl._is_agg_backend("module://mpl_ascii"))

    @patch("perf.plot._plt.show")
    def test_auto_chart_is_the_default(self, mock_show):

        df = self._df()
        seen = []

        def fake_ecdf(_df, _event, **_kw):
            seen.append("ecdf")

        try:
            with patch.dict(pl._CHART, {"ecdf": fake_ecdf}):
                pl.plot(df, event=["cycles"])
        finally:
            plt.close("all")
        self.assertEqual(seen, ["ecdf"])
        mock_show.assert_called_once()

    @patch("perf.plot._plt.show")
    def test_repeated_types_make_new_charts(self, mock_show):

        df = self._df()
        try:
            pl.plot(df, ["line", "scatter"], ["cycles"])
            self.assertEqual(mock_show.call_count, 1)
            fig = plt.gcf()
            visible = [ax for ax in fig.axes if ax.get_visible()]
            self.assertEqual(len(visible), 2)
        finally:
            plt.close("all")

    @patch("perf.plot._plt.show")
    def test_comma_events_make_separate_charts(self, mock_show):

        df = self._df().assign(inst=[1, 2, 3, 4])
        try:
            pl.plot(
                df, ["line"], ["cycles,instructions".replace("instructions", "inst")]
            )
            fig = plt.gcf()
            self.assertEqual(len(fig.axes), 2)
            self.assertEqual([ax.get_ylabel() for ax in fig.axes], ["cycles", "inst"])
            self.assertEqual(fig.axes[0].get_title(), "")
            mock_show.assert_called_once()
        finally:
            plt.close("all")

    @patch("perf.plot._plt.show")
    def test_repeated_events_side_by_side(self, mock_show):

        df = self._df().assign(inst=[1, 2, 3, 4])
        try:
            pl.plot(df, ["line"], [["cycles"], ["inst"]])
            fig = plt.gcf()
            self.assertEqual(len(fig.axes), 2)
            pos = sorted(ax.get_subplotspec().colspan.start for ax in fig.axes)
            self.assertEqual(pos, [0, 1])
            mock_show.assert_called_once()
        finally:
            plt.close("all")

    @patch("perf.plot._plt.show")
    def test_types_events_combined_side_by_side(self, mock_show):

        df = self._df().assign(inst=[1, 2, 3, 4])
        orig_line = pl._CHART["line"]
        orig_scatter = pl._CHART["scatter"]
        line = Mock(wraps=orig_line)
        scatter = Mock(wraps=orig_scatter)
        pl._CHART["line"] = line
        pl._CHART["scatter"] = scatter
        try:
            pl.plot(df, ["line+scatter"], [["cycles"], ["inst"]])
            fig = plt.gcf()
            self.assertEqual(len(fig.axes), 2)
            self.assertEqual(line.call_count, 2)
            self.assertEqual(scatter.call_count, 2)
            mock_show.assert_called_once()
        finally:
            pl._CHART["line"] = orig_line
            pl._CHART["scatter"] = orig_scatter
            plt.close("all")

    @patch("perf.plot._plt.show")
    def test_types_columns_times_events_columns(self, mock_show):

        df = self._df().assign(inst=[1, 2, 3, 4])
        try:
            pl.plot(df, ["line,scatter"], [["cycles"], ["inst"]])
            fig = plt.gcf()
            visible = [ax for ax in fig.axes if ax.get_visible()]
            self.assertEqual(len(visible), 4)
            mock_show.assert_called_once()
        finally:
            plt.close("all")

    @patch("perf.plot._plt.show")
    def test_log_scales_come_from_config(self, mock_show):

        df = self._df()
        try:
            pl.plot(
                df,
                ["line"],
                ["cycles"],
                "samples",
                None,
                None,
                {"logx": True, "logy": True},
            )
            fig = plt.gcf()
            for ax in fig.axes:
                self.assertEqual(ax.get_xscale(), "log")
                self.assertEqual(ax.get_yscale(), "log")
        finally:
            plt.close("all")

    @patch("perf.plot._plt.show")
    def test_log_scales_skip_categorical_x_and_rug_y(self, mock_show):
        df = self._df()
        for chart in ("bar", "point", "box", "violin"):
            with self.subTest(chart=chart):
                try:
                    pl.plot(
                        df,
                        [chart],
                        ["cycles"],
                        groupby=["name"],
                        config={"logx": True, "logy": True},
                    )
                    ax = plt.gcf().axes[0]
                    self.assertEqual(ax.get_xscale(), "linear")
                    self.assertEqual(ax.get_yscale(), "log")
                finally:
                    plt.close("all")
        try:
            pl.plot(df, ["rug"], ["cycles"], config={"logy": True})
            ax = plt.gcf().axes[0]
            self.assertEqual(ax.get_yscale(), "linear")
            ax.figure.canvas.draw()
        finally:
            plt.close("all")

    @patch("perf.plot._show_or_save", return_value=None)
    def test_ascii_log_scales_transform_data_and_ticks(self, _show):
        import numpy as np

        df = pd.DataFrame(
            {
                "name": ["a"] * 5,
                "mode": ["latency"] * 5,
                "samples": [1, 2, 3, 4, 5],
                "cycles": [0.0, 1.0, 10.0, 100.0, 1000.0],
            }
        )
        try:
            with patch.object(pl, "_ensure_backend", return_value="module://mpl_ascii"):
                pl.plot(
                    df,
                    ["line"],
                    ["cycles"],
                    "samples",
                    config={"logx": True, "logy": True},
                )
            ax = plt.gcf().axes[0]
            self.assertEqual(ax.get_xscale(), "linear")
            self.assertEqual(ax.get_yscale(), "linear")
            ydata = np.concatenate(
                [
                    np.asarray(line.get_ydata(), dtype=float)
                    for line in ax.lines
                    if len(line.get_ydata())
                ]
            )
            self.assertTrue(np.isfinite(ydata).all())
            self.assertTrue(np.isclose(ydata.max(), 3.0))
            self.assertIn("1000", [tick.get_text() for tick in ax.get_yticklabels()])
            self.assertNotIn(
                "$", "".join(tick.get_text() for tick in ax.get_yticklabels())
            )
        finally:
            plt.close("all")

    @patch("perf.plot._show_or_save", return_value=None)
    def test_ascii_logx_transforms_ecdf_secondary_data(self, _show):
        import numpy as np

        df = pd.DataFrame(
            {
                "name": ["a"] * 10,
                "cycles": [float(value) for value in range(1, 11)],
            }
        )
        try:
            with patch.object(pl, "_ensure_backend", return_value="module://mpl_ascii"):
                pl.plot(
                    df,
                    ["hist+ecdf"],
                    ["cycles"],
                    groupby=["name"],
                    config={"logx": True},
                )
            fig = plt.gcf()
            self.assertEqual(len(fig.axes), 2)
            primary, secondary = fig.axes
            self.assertEqual(primary.get_xscale(), "linear")
            self.assertEqual(secondary.get_xscale(), "linear")
            xdata = np.concatenate(
                [
                    np.asarray(line.get_xdata(), dtype=float)
                    for line in secondary.lines
                    if len(line.get_xdata())
                ]
            )
            self.assertTrue(np.isfinite(xdata).all())
            self.assertLessEqual(float(xdata.max()), float(np.log10(10.0)) + 1e-9)
        finally:
            plt.close("all")

    @patch("perf.plot._plt.show")
    def test_config_is_read_off_an_object(self, mock_show):
        from types import SimpleNamespace

        df = self._df()
        try:
            pl.plot(
                df,
                ["line"],
                ["cycles"],
                config=SimpleNamespace(logy=True, logx=False),
            )
            fig = plt.gcf()
            for ax in fig.axes:
                self.assertEqual(ax.get_yscale(), "log")
                self.assertEqual(ax.get_xscale(), "linear")
        finally:
            plt.close("all")

    @patch("perf.plot._plt.show")
    def test_config_carries_rcparams(self, mock_show):

        old = plt.rcParams["axes.grid"]
        try:
            pl.plot(self._df(), ["line"], ["cycles"], config={"axes.grid": False})
            self.assertFalse(plt.rcParams["axes.grid"])
        finally:
            plt.rcParams["axes.grid"] = old
            plt.close("all")

    @patch("perf.plot._plt.show")
    def test_config_keeps_log_scales_out_of_rcparams(self, mock_show):

        try:
            pl.plot(self._df(), ["line"], ["cycles"], config={"logx": True})
            self.assertNotIn("logx", plt.rcParams)
            self.assertNotIn("logy", plt.rcParams)
            self.assertEqual(plt.gcf().axes[0].get_xscale(), "log")
        finally:
            plt.close("all")

    @patch("perf.plot._plt.show")
    def test_yaxis_overrides_the_event(self, mock_show):

        df = self._df().assign(inst=[1, 2, 3, 4])
        try:
            pl.plot(df, ["line"], ["cycles"], yaxis="inst")
            fig = plt.gcf()
            self.assertEqual(fig.axes[0].get_ylabel(), "inst")
            plotted = sorted(
                y for line in fig.axes[0].get_lines() for y in line.get_ydata()
            )
            self.assertAlmostEqual(max(plotted), 4.0)
        finally:
            plt.close("all")

    def test_unknown_yaxis_is_reported(self):
        df = self._df()
        with self.assertRaises(KeyError) as ctx:
            pl.plot(df, ["line"], ["cycles"], yaxis="bogus")
        self.assertIn("y column not found in data: 'bogus'", ctx.exception.args[0])

    @patch("perf.plot._plt.show")
    def test_yaxis_and_event_keep_one_column_per_event(self, mock_show):

        df = self._df().assign(inst=[1, 2, 3, 4])
        try:
            pl.plot(df, ["line"], [["cycles"], ["inst"]], yaxis="inst")
            fig = plt.gcf()
            self.assertEqual(len(fig.axes), 2)
            for ax in fig.axes:
                self.assertEqual(ax.get_ylabel(), "inst")
        finally:
            plt.close("all")

    @patch("perf.plot._plt.show")
    def test_errorbar_default(self, mock_show):

        df = pd.DataFrame(
            {
                "name": ["a"] * 8 + ["b"] * 8,
                "samples": list(range(8)) * 2,
                "cycles": list(range(8)) * 2,
            }
        )
        for name in ("line", "bar", "point"):
            orig = pl._CHART[name]
            mocked = Mock(wraps=orig)
            pl._CHART[name] = mocked
            try:
                pl.plot(df, [name], ["cycles"])
                _, kw = mocked.call_args
                self.assertEqual(kw.get("errorbar"), pl._nonnegative_sd)
            finally:
                pl._CHART[name] = orig
                plt.close("all")

    def test_no_group_synthetic_column(self):
        df = self._df()
        out, label = pl.ensure_group(df, ["name"])
        self.assertEqual(label, "name")
        self.assertNotIn("_group", out.columns)

    def test_multi_key_label_is_descriptive(self):
        df = self._df().assign(file=["f"] * 4, mode=["latency"] * 4)
        out, label = pl.ensure_group(df, ["file", "name", "mode"])
        self.assertEqual(label, "file/name/mode")
        self.assertNotIn("_group", out.columns)
        self.assertIn("file/name/mode", out.columns)

    def test_default_group_expands_data_columns(self):
        df = self._df().assign(
            file=["f"] * 4,
            mode=["latency"] * 4,
            **{"data.rdi": [15, 15, 16, 16]},
        )
        out, label = pl.ensure_group(df)
        self.assertEqual(label, "file/name/mode/data.rdi")
        self.assertIn(label, out.columns)

    def test_wildcard_group_expands_data_columns(self):
        df = self._df().assign(
            file=["f"] * 4,
            mode=["latency"] * 4,
            **{"data.rdi": [15, 15, 16, 16]},
        )
        out, label = pl.ensure_group(df, ["file", "name", "mode", "data.*"])
        self.assertEqual(label, "file/name/mode/data.rdi")
        self.assertIn(label, out.columns)

    def test_empty_groupby_means_no_hue(self):
        df = self._df()
        _, label = pl.ensure_group(df, [])
        self.assertIsNone(label)

    @patch("perf.plot._plt.show")
    def test_no_titles_axis_labels_show_event(self, mock_show):

        df = self._df()
        try:
            pl.plot(df, ["line"], ["cycles"])
            fig = plt.gcf()
            for ax in fig.axes:
                self.assertEqual(ax.get_title(), "")
            self.assertEqual(fig.axes[0].get_ylabel(), "cycles")
        finally:
            plt.close("all")

    @patch("perf.plot._plt.show")
    def test_legend_fontsize_medium(self, mock_show):

        self.assertEqual(pl._legend_kwargs()["fontsize"], "medium")
        df = self._df()
        try:
            pl.plot(df, ["line"], ["cycles"])
            fig = plt.gcf()
            self.assertTrue(len(fig.legends) >= 1)
            import matplotlib as mpl

            expected = (
                mpl.rcParams["font.size"] * mpl.font_manager.font_scalings["medium"]
            )
            for leg in fig.legends:
                for txt in leg.get_texts():
                    self.assertAlmostEqual(txt.get_fontsize(), expected)
        finally:
            plt.close("all")

    @patch("perf.plot._plt.show")
    def test_duration_time_ns_label_and_values(self, mock_show):

        df = pd.DataFrame(
            {
                "name": ["a", "a", "b", "b"],
                "samples": [0, 1, 0, 1],
                "duration_time": [1.0, 2.0, 3.0, 4.0],
            }
        )
        try:
            pl.plot(df, ["line"], ["duration_time"])
            fig = plt.gcf()
            self.assertEqual(fig.axes[0].get_ylabel(), "duration_time[ns]")
            plotted = sorted(
                y for line in fig.axes[0].get_lines() for y in line.get_ydata()
            )
            self.assertTrue(plotted)
            self.assertAlmostEqual(min(plotted), 1.0, places=5)
            self.assertAlmostEqual(max(plotted), 4.0, places=5)
        finally:
            plt.close("all")

    @patch("perf.plot._plt.show")
    def test_duration_time_per_operation(self, mock_show):

        df = pd.DataFrame(
            {
                "name": ["a", "a"],
                "samples": [0, 1],
                "operations": [2, 2],
                "duration_time": [4.0, 6.0],
            }
        )
        try:
            pl.plot(df, ["line"], ["duration_time"])
            fig = plt.gcf()
            self.assertEqual(fig.axes[0].get_ylabel(), "duration_time[ns]/operations")
        finally:
            plt.close("all")

    @patch("perf.plot._plt.show")
    def test_duration_per_op_explicit_both_render(self, mock_show):

        df = pd.DataFrame(
            {
                "name": ["a", "a"],
                "samples": [0, 1],
                "operations": [2, 2],
                "duration_time": [4.0, 6.0],
            }
        )
        df["duration_time/operations"] = df["duration_time"] / df["operations"]
        try:
            pl.plot(df, ["line"], ["duration_time", "duration_time/operations"])
            fig = plt.gcf()
            visible = [ax for ax in fig.axes if ax.get_visible()]
            self.assertEqual(len(visible), 2)
            self.assertEqual(visible[0].get_ylabel(), "duration_time[ns]/operations")
            self.assertEqual(visible[1].get_ylabel(), "duration_time[ns]/operations")
        finally:
            plt.close("all")

    @patch("perf.plot._plt.show")
    def test_duration_per_op_alone_shows_ns(self, mock_show):

        df = pd.DataFrame(
            {
                "name": ["a", "a"],
                "samples": [0, 1],
                "duration_time/operations": [2.0, 3.0],
            }
        )
        try:
            pl.plot(df, ["line"], ["duration_time/operations"])
            fig = plt.gcf()
            self.assertEqual(fig.axes[0].get_ylabel(), "duration_time[ns]/operations")
            plotted = sorted(
                y for line in fig.axes[0].get_lines() for y in line.get_ydata()
            )
            self.assertTrue(plotted)
            self.assertAlmostEqual(min(plotted), 2.0, places=5)
            self.assertAlmostEqual(max(plotted), 3.0, places=5)
        finally:
            plt.close("all")

    @patch("perf.plot._plt.show")
    def test_bar_mean_dots(self, mock_show):

        df = pd.DataFrame(
            {
                "name": ["a"] * 8 + ["b"] * 8,
                "samples": list(range(8)) * 2,
                "cycles": list(range(8)) * 2,
            }
        )
        try:
            pl.plot(df, ["bar"], ["cycles"])
            fig = plt.gcf()
            dots = [
                c
                for ax in fig.axes
                for c in ax.collections
                if "PathCollection" in type(c).__name__
            ]
            self.assertEqual(len(dots), 2)
            for d in dots:
                for _x, y in d.get_offsets().tolist():
                    self.assertGreater(y, 0)
        finally:
            plt.close("all")

    @patch("perf.plot._plt.show")
    def test_errorbar_caps_and_markers(self, mock_show):

        df = pd.DataFrame(
            {
                "name": ["a"] * 8 + ["b"] * 8,
                "samples": list(range(8)) * 2,
                "cycles": list(range(8)) * 2,
            }
        )
        for name in ("bar", "point"):
            orig = pl._CHART[name]
            mocked = Mock(wraps=orig)
            pl._CHART[name] = mocked
            try:
                pl.plot(df, [name], ["cycles"])
                _, kw = mocked.call_args
                self.assertEqual(kw.get("errorbar"), pl._nonnegative_sd)
                self.assertEqual(kw.get("capsize"), pl._ERRORBAR_CAPS)
                self.assertLessEqual(kw.get("capsize"), 0.1)
            finally:
                pl._CHART[name] = orig
                plt.close("all")
        orig = pl._CHART["line"]
        mocked = Mock(wraps=orig)
        pl._CHART["line"] = mocked
        try:
            pl.plot(df, ["line"], ["cycles"])
            _, kw = mocked.call_args
            self.assertEqual(kw.get("errorbar"), pl._nonnegative_sd)
            self.assertEqual(kw.get("err_style"), "bars")
            self.assertEqual(kw.get("marker"), "o")
            self.assertEqual(kw.get("err_kws", {}).get("capsize"), pl._LINE_ERR_CAPS)
            self.assertLessEqual(kw.get("err_kws", {}).get("capsize"), 3)
        finally:
            pl._CHART["line"] = orig
            plt.close("all")

    def test_errorbar_never_below_zero(self):
        lo, hi = pl._nonnegative_sd([0.5, 0.1, 0.0, 2.0])
        self.assertGreaterEqual(lo, 0.0)
        self.assertGreaterEqual(hi, lo)
        lo, hi = pl._nonnegative_sd([5.0, 5.0, 5.0])
        self.assertEqual((lo, hi), (5.0, 5.0))
        lo, hi = pl._nonnegative_sd([])
        self.assertEqual((lo, hi), (0.0, 0.0))

    def test_no_nan_in_group_labels(self):
        import numpy as np

        df = pd.DataFrame(
            {
                "file": [np.nan, np.nan],
                "name": ["t", "t"],
                "mode": ["latency", "latency"],
                "cycles": [10, 20],
            }
        )
        out, label = pl.ensure_group(df, ["file", "name", "mode"])
        self.assertEqual(label, "file/name/mode")
        self.assertEqual(out[label].tolist(), ["t/latency", "t/latency"])
        self.assertFalse(out[label].str.contains("nan").any())

    def test_group_cell_blanks_missing_strings(self):
        import numpy as np

        from perf.pmc import _text

        self.assertEqual(_text(np.nan), "")
        self.assertEqual(_text(None), "")
        self.assertEqual(_text("nan"), "")
        self.assertEqual(_text("None"), "")
        self.assertEqual(_text(""), "")
        self.assertEqual(_text("a.out@abc"), "a.out@abc")

    def test_single_key_nan_blanked(self):
        import numpy as np

        df = pd.DataFrame({"file": [np.nan, np.nan], "cycles": [10, 20]})
        out, label = pl.ensure_group(df, ["file"])
        self.assertEqual(label, "file")
        self.assertEqual(out[label].tolist(), ["", ""])


class TestFlowGraph(unittest.TestCase):
    def setUp(self):
        pl._ensure_backend("Agg")
        patcher = patch.object(pl, "_ensure_backend", return_value="Agg")
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(plt.close, "all")

    def _df(self):
        return pd.DataFrame(
            {
                "address": [0x1000, 0x1002, 0x1004],
                "size": [2, 2, 1],
                "encoding": ["81 f9 01 00 00 00", "75 fc", "c3"],
                "assembly-intel": ["cmp eax, 1", "jne .L1000", "ret"],
            }
        )

    def test_mode_and_helpers(self):
        self.assertEqual(pl._asm_parts("jne .L1000"), ("jne", ".L1000"))
        self.assertEqual(pl._asm_parts(""), ("", ""))
        self.assertTrue(pl._is_branch("jne"))
        self.assertFalse(pl._is_branch("mov"))
        self.assertTrue(pl._is_terminator("ret"))
        self.assertTrue(pl._is_terminator("jmp"))
        self.assertFalse(pl._is_terminator("mov"))
        self.assertEqual(pl._branch_target("jne", ".L1000"), 0x1000)
        self.assertEqual(pl._branch_target("jne", "0x1000"), 0x1000)
        self.assertIsNone(pl._branch_target("jne", "[rax]"))
        self.assertIsNone(pl._branch_target("mov", "0x1000"))

    def test_dot_keeps_every_instruction_and_no_ellipsis(self):
        df = pd.DataFrame(
            {
                "address": [0x1000 + i for i in range(7)],
                "size": [1] * 7,
                "encoding": ["90"] * 7,
                "assembly-intel": [
                    "nop 1",
                    "nop 22",
                    "nop 333",
                    "nop 4444",
                    "nop 55555",
                    "nop 666666",
                    "ret",
                ],
            }
        )
        graph = pl._flow_from_frame(df)
        self.assertEqual(len(graph["nodes"]), 1)
        source = pl._flow_dot_source(graph)
        for index in range(1, 7):
            self.assertIn(f"nop {str(index) * index}", source)
        self.assertNotIn("...", source)

    def test_dot_handles_an_empty_graph(self):
        source = pl._flow_dot_source(pl._empty_flow())
        self.assertIn("no control flow data", source)

    def test_dot_uses_compact_font_and_no_none_labels(self):
        source = pl._flow_dot_source(pl._flow_from_frame(self._df()))
        self.assertIn("fontsize=8", source)
        self.assertNotIn("label=None", source)
        self.assertNotIn('label="None"', source)

    def test_flow_render_dot_writes_a_png(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "cfg.png"
            result = pl._flow_render_dot(pl._empty_flow(), path)
            self.assertEqual(result, str(path))
            self.assertTrue(path.read_bytes().startswith(b"\x89PNG"))

    def test_frame_builds_blocks_edges_and_self_loops(self):
        graph = pl._flow_from_frame(self._df())
        self.assertEqual([node["id"] for node in graph["nodes"]], [0x1000, 0x1004])
        self.assertEqual(
            {node["id"]: node["kind"] for node in graph["nodes"]},
            {0x1000: "entry", 0x1004: "return"},
        )
        edges = {
            (edge["source"], edge["target"]): edge["kind"] for edge in graph["edges"]
        }
        self.assertEqual(edges[(0x1000, 0x1000)], "conditional")
        self.assertEqual(edges[(0x1000, 0x1004)], "fallthrough")
        self.assertEqual(graph["entry"], 0x1000)

    def test_frame_without_columns_or_rows_is_empty(self):
        self.assertEqual(pl._flow_from_frame(pd.DataFrame()), pl._empty_flow())
        self.assertEqual(
            pl._flow_from_frame(pd.DataFrame({"assembly-intel": ["ret"]})),
            pl._empty_flow(),
        )
        df = pd.DataFrame(
            {
                "address": ["bad", 0x1000],
                "size": [1, 1],
                "encoding": ["90", "c3"],
                "assembly-intel": ["", "ret"],
            }
        )
        graph = pl._flow_from_frame(df)
        self.assertEqual([node["id"] for node in graph["nodes"]], [0x1000])
        self.assertEqual(graph["edges"], [])

    def test_frame_requires_address_size_and_assembly(self):
        for df in (
            pd.DataFrame(
                {
                    "size": [2, 2, 1],
                    "assembly-intel": ["cmp eax, 1", "jne .L1000", "ret"],
                }
            ),
            pd.DataFrame(
                {
                    "encoding": ["75 fc", "c3"],
                    "assembly-intel": ["jne .L1004", "ret"],
                }
            ),
            pd.DataFrame({"encoding": ["75 fc", "c3"], "size": [2, 1]}),
        ):
            with self.subTest(columns=df.columns.tolist()):
                self.assertEqual(pl._flow_from_frame(df), pl._empty_flow())
        self.assertFalse(pl._has_flow_columns(None))
        df = pd.DataFrame(
            {
                "address": [0x1000, 0x1002, 0x1004],
                "size": [2, 2, 1],
                "assembly-intel": ["cmp eax, 1", "jne .L1000", "ret"],
            }
        )
        self.assertTrue(pl._has_flow_columns(df))
        self.assertNotEqual(pl._flow_from_frame(df), pl._empty_flow())
        df = pd.DataFrame(
            {
                "encoding": ["81 f9 01 00 00 00", "75 fc", "c3"],
                "size": [2, 2, 1],
                "assembly-intel": ["cmp eax, 1", "jne .L4", "ret"],
            }
        )
        self.assertEqual(pl._flow_from_frame(df), pl._empty_flow())
        self.assertFalse(pl._has_flow_columns(df))
        self.assertEqual(pl._missing_flow_columns(df), ["address"])

    def test_frame_skips_duplicate_and_invalid_rows(self):
        df = pd.DataFrame(
            {
                "address": [0x1000, 0x1000, 0x1002, "bad"],
                "size": [2, 2, 1, 1],
                "encoding": ["90", "90", "90", "90"],
                "assembly-intel": ["cmp eax, 1", "jne .L1000", "ret", "nop"],
            }
        )
        graph = pl._flow_from_frame(df)
        self.assertEqual([node["id"] for node in graph["nodes"]], [0x1000])
        self.assertEqual(graph["edges"], [])
        df = pd.DataFrame(
            {
                "address": ["bad"],
                "size": [1],
                "encoding": ["90"],
                "assembly-intel": ["nop"],
            }
        )
        self.assertEqual(pl._flow_from_frame(df), pl._empty_flow())
        df = pd.DataFrame(
            {
                "address": ["0x1000"],
                "size": ["2"],
                "encoding": ["90"],
                "assembly-intel": ["nop"],
            }
        )
        graph = pl._flow_from_frame(df)
        self.assertEqual(graph["entry"], 0x1000)

    def test_asm_columns_include_output_headers(self):
        self.assertEqual(
            pl._ASM_COLUMNS,
            (
                "assembly-intel",
                "assembly-att",
                ".intel_syntax",
                ".att_syntax",
            ),
        )

    def test_frame_accepts_display_header_columns(self):
        for column in (".intel_syntax", ".att_syntax"):
            with self.subTest(column=column):
                df = pd.DataFrame(
                    {
                        "address": [0x1000, 0x1002, 0x1004],
                        "size": [2, 2, 1],
                        "encoding": ["81 f9 01 00 00 00", "75 fc", "c3"],
                        column: ["cmp eax, 1", "jne .L1000", "ret"],
                    }
                )
                graph = pl._flow_from_frame(df)
                self.assertEqual(len(graph["nodes"]), 2)
                self.assertEqual(graph["entry"], 0x1000)

    def test_frame_ignores_removed_flow_assembly_columns(self):
        df = pd.DataFrame(
            {
                "address": [0x1000, 0x1002, 0x1004],
                "size": [2, 2, 1],
                "encoding": ["81 f9 01 00 00 00", "75 fc", "c3"],
                "assembly-intel-flow": ["cmp eax, 1", "jne .L1000", "ret"],
            }
        )
        self.assertEqual(pl._flow_from_frame(df), pl._empty_flow())

    def test_frame_edge_labels_and_fallthrough_gaps(self):
        df = pd.DataFrame(
            {
                "address": [0x1000, 0x1010],
                "size": [2, 1],
                "encoding": ["90 90", "c3"],
                "assembly-intel": ["nop", "ret"],
            }
        )
        graph = pl._flow_from_frame(df)
        self.assertEqual(len(graph["nodes"]), 2)
        self.assertEqual(graph["edges"], [])

    def test_flow_for_prefers_attached_graph(self):
        graph = {"nodes": [{"id": 1, "labels": []}], "edges": [], "entry": 1}
        df = pd.DataFrame({"address": [0x1000]})
        df.attrs["flow_graph"] = graph
        self.assertIs(pl._flow_for(df), graph)
        self.assertIs(pl.flow_graph(graph), graph)
        self.assertEqual(pl.flow_graph(self._df())["entry"], 0x1000)
        with self.assertRaisesRegex(ValueError, "DataFrame"):
            pl.flow_graph("a.out")

    def test_draw_empty_flow_and_connected(self):
        _fig, ax = plt.subplots()
        pl._draw_flow(ax, pl._empty_flow())
        self.assertTrue(ax.texts)
        _fig, ax = plt.subplots()
        graph = pl._flow_from_frame(self._df())
        pl._draw_flow(ax, graph)
        self.assertGreaterEqual(len(ax.patches), 2)
        self.assertGreaterEqual(len(ax.texts), 2)
        self.assertFalse(ax.axison)

    def test_draw_flow_uses_node_and_edge_colors(self):
        from matplotlib.patches import Polygon

        _fig, ax = plt.subplots()
        graph = pl._flow_from_frame(self._df())
        pl._draw_flow(ax, graph)
        faces = {tuple(patch.get_facecolor()) for patch in ax.patches}
        self.assertGreater(len(faces), 1)
        arrows = {
            tuple(patch.get_facecolor())
            for patch in ax.patches
            if isinstance(patch, Polygon)
        }
        self.assertGreater(len(arrows), 1)
        self.assertNotIn(
            tuple(pl._plt.matplotlib.colors.to_rgba("#666666")),
            arrows,
        )

    def test_draw_flow_dark_theme_uses_black_boxes_and_white_text(self):
        from matplotlib.patches import Rectangle

        fig, ax = plt.subplots()
        fig.set_facecolor("black")
        pl._draw_flow(ax, pl._flow_from_frame(self._df()))
        boxes = [patch for patch in ax.patches if isinstance(patch, Rectangle)]
        self.assertTrue(boxes)
        for box in boxes:
            self.assertEqual(
                tuple(box.get_facecolor()),
                tuple(pl._plt.matplotlib.colors.to_rgba("#000000")),
            )
        self.assertTrue(ax.texts)
        self.assertTrue(all(text.get_color() == "#ffffff" for text in ax.texts))

    def test_draw_flow_sixel_fits_the_terminal(self):
        fig, ax = plt.subplots()
        with (
            patch.object(
                pl._plt, "get_backend", return_value="module://matplotlib_backend_sixel"
            ),
            patch.object(pl, "_available_inches", return_value=(4.0, 3.0)),
        ):
            pl._draw_flow(ax, pl._flow_from_frame(self._df()))
        width, height = fig.get_size_inches()
        self.assertLessEqual(width, 4.0)
        self.assertLessEqual(height, 3.0)

    def test_flow_layout_uses_straight_routed_segments(self):
        _boxes, _positions, routes = pl._flow_display_layout(
            pl._flow_from_frame(self._df())
        )
        self.assertTrue(routes)
        for route, _kind, _source, _target in routes:
            for first, second in zip(route, route[1:]):
                self.assertTrue(
                    first[0] == second[0] or first[1] == second[1] or len(route) == 2
                )

    def test_plot_flow_does_not_need_an_event(self):
        with patch("perf.plot._plt.show") as show:
            pl.plot(self._df(), ["cfg"])
        show.assert_called_once()

    @patch("perf.plot._plt.show")
    def test_plot_flow_shows_instead_of_printing(self, show):
        with patch("builtins.print") as printed:
            pl.plot(self._df(), ["cfg"], config={"backend": "sixel"})
        show.assert_called_once()
        printed.assert_not_called()

    def test_plot_flow_writes_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "cfg.png"
            pl.plot(self._df(), ["cfg"], output=str(path))
            self.assertTrue(path.is_file())

    def test_plot_flow_writes_dot_source(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "cfg.dot"
            pl.plot(self._df(), ["cfg"], output=str(path))
            text = path.read_text()
            self.assertIn("digraph", text)
            self.assertIn("cmp eax, 1", text)
            self.assertIn("jne .L1000", text)
            self.assertNotIn("...", text)

    def test_plot_flow_output_directory_uses_a_png(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "graphs"
            pl.plot(self._df(), ["cfg"], output=str(out))
            path = out / "cfg.png"
            self.assertTrue(path.is_file())

    def test_plot_flow_ascii_writes_chart(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "cfg.txt"
            with patch.object(pl, "_ensure_backend", return_value="module://mpl_ascii"):
                pl.plot(self._df(), ["cfg"], config={"backend": "ascii"}, output=path)
            text = Path(path).read_text(encoding="utf-8")
            self.assertIn("cmp eax, 1", text)
            self.assertTrue(any(char in text for char in "┌└┐┘"))


class TestPlotLayout(unittest.TestCase):
    def setUp(self):
        pl._ensure_backend("Agg")
        patcher = patch.object(pl, "_ensure_backend", return_value="Agg")
        patcher.start()
        self.addCleanup(patcher.stop)

    def _df(self):
        return pd.DataFrame(
            {
                "name": ["a", "a", "b", "b"],
                "samples": [0, 1, 0, 1],
                "cycles": [10, 20, 30, 40],
            }
        )

    def test_duration_label_with_threads(self):
        df = pd.DataFrame(
            {
                "name": ["a", "a"],
                "samples": [0, 1],
                "operations": [2, 2],
                "threads": [2, 2],
                "duration_time": [8.0, 12.0],
            }
        )
        self.assertEqual(
            pl._duration_axis_label(df), "duration_time[ns]/operations/threads"
        )
        vals = pl._duration_ns_values(df).tolist()
        self.assertEqual(vals, [2.0, 3.0])

    def test_duration_per_op_divides_threads(self):
        df = pd.DataFrame(
            {
                "duration_time/operations": [4.0, 6.0],
                "threads": [2, 2],
            }
        )
        self.assertEqual(pl._duration_per_op_ns_values(df).tolist(), [2.0, 3.0])

    @patch("perf.plot._plt.show")
    def test_multi_event_grid_figure(self, mock_show):

        df = self._df().assign(inst=[1, 2, 3, 4])
        try:
            pl.plot(
                df,
                ["line"],
                [["cycles"], ["inst"], ["cycles"], ["inst"]],
            )
            fig = plt.gcf()
            self.assertEqual(len(fig.axes), 2)
            self.assertTrue(fig.axes[0].get_ylabel())
        finally:
            plt.close("all")

    def test_legend_below_stays_inside_figure(self):

        fig, _ = plt.subplots()
        try:
            lines = []
            labels = []
            for i in range(6):
                line = plt.plot([0, 1], [i, i], label=f"grp {i}")[0]
                lines.append(line)
                labels.append(f"grp {i}")
            leg = pl._move_legend_below(fig, lines, labels)
            fig.canvas.draw()
            renderer = fig.canvas.get_renderer()
            bb = leg.get_window_extent(renderer)
            fig_bb = fig.get_window_extent(renderer)
            self.assertGreaterEqual(bb.y0, fig_bb.y0 - 0.5)
            self.assertLessEqual(bb.y1, fig_bb.y1 + 0.5)
            self.assertLessEqual(bb.x1, fig_bb.x1 + 0.5)
            self.assertLessEqual(bb.x0, fig_bb.x0 + 0.5)
        finally:
            plt.close("all")

    def test_legend_below_clears_axes_for_many_labels(self):

        fig, _ = plt.subplots(figsize=(6, 4))
        try:
            labels = [f"group-{i:02d}-very-long-name" for i in range(20)]
            handles = [plt.Line2D([], [], label=lab) for lab in labels]
            leg = pl._move_legend_below(fig, handles, labels)
            fig.canvas.draw()
            renderer = fig.canvas.get_renderer()
            bb = leg.get_window_extent(renderer)
            top = min(ax.get_tightbbox(renderer).y0 for ax in fig.axes)
            self.assertLessEqual(bb.y1, top + 0.5)
        finally:
            plt.close("all")

    def test_legend_below_preserves_axes_size(self):

        fig, ax = plt.subplots(figsize=(6, 4))
        try:
            fig.tight_layout()
            width, height = (float(value) for value in fig.get_size_inches())
            position = ax.get_position()
            axes_width = position.width * width
            axes_height = position.height * height
            labels = [f"group-{i}" for i in range(12)]
            handles = [plt.Line2D([], [], label=label) for label in labels]
            leg = pl._move_legend_below(fig, handles, labels)
            new_width, new_height = (float(v) for v in fig.get_size_inches())
            self.assertGreater(new_height, height)
            new_position = ax.get_position()
            self.assertAlmostEqual(new_position.width * new_width, axes_width, places=2)
            self.assertAlmostEqual(
                new_position.height * new_height, axes_height, places=2
            )
            fig.canvas.draw()
            renderer = fig.canvas.get_renderer()
            legend_bb = leg.get_window_extent(renderer)
            axes_bb = ax.get_window_extent(renderer)
            self.assertLessEqual(legend_bb.y1, axes_bb.y0 + 0.5)
        finally:
            plt.close("all")

    def test_single_legend_omits_oversized_ascii_legend(self):

        fig, ax = plt.subplots()
        ax.plot([0, 1], [0, 1], label="a")
        try:
            labels = [f"group-{i}" for i in range(pl._ASCII_LEGEND_MAX + 1)]
            entries = {label: plt.Line2D([], []) for label in labels}
            with patch.object(pl, "_ascii_canvas", return_value=True):
                self.assertEqual(pl._single_legend(fig, [ax], entries=entries), 0)
            self.assertEqual(len(fig.legends), 0)
            self.assertEqual(fig._perf_ascii_legend, labels)
        finally:
            plt.close("all")

    def test_legend_below_reserves_ascii_rows(self):

        fig, _ = plt.subplots(figsize=(10, 4.8))
        try:
            labels = [f"g{i}" for i in range(12)]
            handles = [plt.Line2D([], [], label=lab) for lab in labels]
            with patch.object(pl, "_ascii_canvas", return_value=True):
                pl._move_legend_below(fig, handles, labels)
            self.assertGreaterEqual(
                fig.axes[0].get_position().bounds[1],
                pl._ascii_legend_height(fig, labels),
            )
        finally:
            plt.close("all")


class TestLegendLayout(unittest.TestCase):
    def setUp(self):
        pl._ensure_backend("Agg")

    def _fig(self):

        return plt.subplots(figsize=(6, 4))

    def _handles(self, labels):
        return [Line2D([], [], label=label) for label in labels]

    def test_shorten_legend_label_branches(self):
        self.assertEqual(pl._shorten_legend_label("abcdef", 0), "")
        self.assertEqual(pl._shorten_legend_label("abcdef", 3), "abc")
        self.assertEqual(pl._shorten_legend_label("abc", 5), "abc")
        self.assertEqual(pl._shorten_legend_label("abcdefghijklmnop", 10), "abcdefg...")
        self.assertEqual(
            pl._shorten_legend_label("abcdefghijklmnop", 14), "abcdef...lmnop"
        )

    def test_fit_legend_below_empty_labels(self):

        fig, _ = plt.subplots()
        try:
            result = pl._fit_legend_below(fig, [], [], 1, 4, 100, None, None)
            self.assertEqual(result, (None, None, 1, "medium", []))
        finally:
            plt.close(fig)

    def test_fit_legend_below_rejects_wide_then_accepts(self):
        fig = Mock()
        wide = Mock()
        wide.get_window_extent.return_value = types.SimpleNamespace(
            width=500, height=20
        )
        wide.remove.side_effect = RuntimeError("cannot remove")
        ok = Mock()
        ok.get_window_extent.return_value = types.SimpleNamespace(width=80, height=20)
        fig.legend.side_effect = [wide, ok]
        with patch.object(pl, "_layout_renderer", return_value=object()):
            leg, bbox, ncol, fontsize, labels = pl._fit_legend_below(
                fig,
                ["h1", "h2"],
                ["long label 1", "long label 2"],
                1,
                10,
                100,
                2.0,
                5.0,
            )
        self.assertIs(leg, ok)
        self.assertIs(bbox, ok.get_window_extent.return_value)
        self.assertEqual(ncol, 2)
        self.assertEqual(fontsize, 10)
        self.assertEqual(len(labels), 2)
        wide.remove.assert_called_once()

    def test_fit_legend_below_without_renderer(self):
        fig = Mock()
        leg = Mock()
        leg.get_window_extent.side_effect = RuntimeError("no renderer")
        fig.legend.return_value = leg
        with patch.object(pl, "_layout_renderer", return_value=None):
            out_leg, bbox, ncol, fontsize, labels = pl._fit_legend_below(
                fig, ["h1"], ["group-0"], 1, 10, 100, None, None
            )
        self.assertIs(out_leg, leg)
        self.assertIsNone(bbox)
        self.assertEqual((ncol, fontsize, labels), (1, 10, ["group-0"]))

    def test_fit_legend_below_truncates_for_tight_height(self):
        fig = Mock()
        labels = [f"group-{i}" for i in range(12)]
        handles = self._handles(labels)

        def make_legend(used_handles, used_labels, **kwargs):
            leg = Mock()
            leg.remove = Mock()
            if used_labels == [labels[0]]:
                leg.get_window_extent.return_value = types.SimpleNamespace(
                    width=10, height=1000
                )
                leg.remove.side_effect = RuntimeError("cannot remove probe")
            else:
                leg.get_window_extent.return_value = types.SimpleNamespace(
                    width=10, height=300
                )
            return leg

        fig.legend.side_effect = make_legend
        with patch.object(pl, "_layout_renderer", return_value=object()):
            leg, bbox, ncol, fontsize, fitted = pl._fit_legend_below(
                fig, handles, labels, 1, 10, 100, None, 1.0
            )
        self.assertIsNotNone(leg)
        self.assertIsNotNone(bbox)
        self.assertEqual(ncol, 8)
        self.assertEqual(fontsize, 6)
        self.assertEqual(len(fitted), 8)
        self.assertEqual(fitted[-1], "... (+5 more)")

    def test_fit_legend_below_handles_probe_failure(self):
        fig = Mock()
        labels = [f"group-{i}" for i in range(12)]
        handles = self._handles(labels)

        def make_legend(used_handles, used_labels, **kwargs):
            leg = Mock()
            leg.remove = Mock()
            if len(used_labels) == 1:
                leg.get_window_extent.side_effect = RuntimeError("probe failed")
            else:
                leg.get_window_extent.return_value = types.SimpleNamespace(
                    width=10, height=300
                )
            return leg

        fig.legend.side_effect = make_legend
        with patch.object(pl, "_layout_renderer", return_value=object()):
            _leg, _bbox, _ncol, _fontsize, fitted = pl._fit_legend_below(
                fig, handles, labels, 1, 10, 100, None, 1.0
            )
        self.assertEqual(fitted[-1], "... (+4 more)")
        self.assertEqual(len(fitted), 9)

    def test_fit_legend_below_handles_final_extent_failure(self):
        fig = Mock()
        labels = ["group-0", "group-1"]
        handles = self._handles(labels)
        calls = {"count": 0}

        def make_legend(used_handles, used_labels, **kwargs):
            calls["count"] += 1
            leg = Mock()
            leg.remove = Mock()
            if len(used_labels) == 1:
                leg.get_window_extent.return_value = types.SimpleNamespace(
                    width=10, height=10
                )
            elif calls["count"] > 10:
                leg.get_window_extent.side_effect = RuntimeError("final failed")
            else:
                leg.get_window_extent.return_value = types.SimpleNamespace(
                    width=10, height=300
                )
            return leg

        fig.legend.side_effect = make_legend
        with patch.object(pl, "_layout_renderer", return_value=object()):
            leg, bbox, _ncol, _fontsize, fitted = pl._fit_legend_below(
                fig, handles, labels, 1, 10, 100, None, 5.0
            )
        self.assertIsNotNone(leg)
        self.assertIsNone(bbox)
        self.assertEqual(fitted, labels)

    def test_move_legend_below_respects_limits_and_shrinks_axes(self):

        fig, ax = self._fig()
        try:
            labels = [f"group-{i}" for i in range(4)]
            leg = pl._move_legend_below(
                fig,
                self._handles(labels),
                labels,
                max_width=5.0,
                max_height=4.3,
            )
            width, height = (float(v) for v in fig.get_size_inches())
            self.assertLessEqual(width, 5.0 + 1e-9)
            self.assertLessEqual(height, 4.3 + 1e-9)
            fig.canvas.draw()
            renderer = fig.canvas.get_renderer()
            legend_bb = leg.get_window_extent(renderer)
            axes_bb = ax.get_window_extent(renderer)
            self.assertLessEqual(legend_bb.y1, axes_bb.y0 + 0.5)
        finally:
            plt.close(fig)

    def test_move_legend_below_tolerates_bad_limits(self):
        def make_fig():
            fig = Mock()
            fig.get_size_inches.return_value = (10, 5)
            fig.dpi = 100
            fig.axes = []
            fig.legends = []
            legend = Mock()
            legend.get_window_extent.side_effect = RuntimeError
            fig.legend.return_value = legend
            return fig, legend

        fig, legend = make_fig()
        self.assertIs(
            pl._move_legend_below(fig, [1], ["a"], max_width="bad", max_height="bad"),
            legend,
        )
        fig, legend = make_fig()
        self.assertIs(
            pl._move_legend_below(fig, [1], ["a"], max_width=0, max_height=-1),
            legend,
        )
        fig, legend = make_fig()
        fig.dpi = 0
        self.assertIs(pl._move_legend_below(fig, [1], ["a"]), legend)

    def test_move_legend_below_falls_back_when_fitting_raises(self):

        fig, _ = self._fig()
        try:
            labels = ["group-1", "group-2"]
            with patch.object(
                pl, "_fit_legend_below", side_effect=RuntimeError("boom")
            ):
                leg = pl._move_legend_below(
                    fig, self._handles(labels), labels, max_width=5.0
                )
            self.assertIsNotNone(leg)
        finally:
            plt.close(fig)

    def test_move_legend_below_survives_remove_failures(self):
        fig = Mock()
        fig.get_size_inches.return_value = (10, 5)
        fig.dpi = 100
        fig.axes = []
        fig.legends = []
        legend = Mock()
        legend.get_window_extent.return_value = types.SimpleNamespace(
            width=5000, height=50, x0=0, x1=5000, y0=0, y1=50
        )
        legend.remove.side_effect = RuntimeError("cannot remove")
        fig.legend.return_value = legend
        with patch.object(pl, "_legend_below_ncol", return_value=4):
            self.assertIs(pl._move_legend_below(fig, [1], ["a", "b"]), legend)

    def test_move_legend_below_zero_size_and_resize_failure(self):
        fig = Mock()
        fig.get_size_inches.return_value = (0, 0)
        fig.dpi = 100
        fig.axes = []
        fig.legends = []
        legend = Mock()
        legend.get_window_extent.return_value = types.SimpleNamespace(
            width=0, height=0, x0=0, x1=0, y0=0, y1=0
        )
        fig.legend.return_value = legend
        self.assertIs(pl._move_legend_below(fig, [1], ["a"]), legend)

        fig = Mock()
        fig.get_size_inches.return_value = (10, 5)
        fig.dpi = 100
        fig.axes = []
        fig.legends = []
        legend = Mock()
        legend.get_window_extent.return_value = types.SimpleNamespace(
            width=10, height=5, x0=0, x1=10, y0=0, y1=5
        )
        fig.legend.return_value = legend
        fig.set_size_inches.side_effect = RuntimeError("no resize")
        self.assertIs(pl._move_legend_below(fig, [1], ["a"]), legend)

    def test_move_legend_below_ignores_axes_position_failures(self):

        fig, ax = self._fig()
        try:
            with patch.object(ax, "set_position", side_effect=RuntimeError("locked")):
                leg = pl._move_legend_below(fig, self._handles(["a"]), ["a"])
            self.assertIsNotNone(leg)
        finally:
            plt.close(fig)

    def test_single_legend_forwards_max_size_and_tolerates_bad_size(self):

        fig, ax = plt.subplots()
        ax.plot([0, 1], [0, 1], label="a")
        try:
            with patch.object(pl, "_move_legend_below", return_value=Mock()) as below:
                self.assertEqual(pl._single_legend(fig, [ax], max_size=(5, 3)), 1)
            self.assertEqual(below.call_args.kwargs, {"max_width": 5, "max_height": 3})
            with patch.object(pl, "_move_legend_below", return_value=Mock()) as below:
                self.assertEqual(pl._single_legend(fig, [ax], max_size=[5, 3]), 1)
            self.assertEqual(below.call_args.kwargs, {"max_width": 5, "max_height": 3})
            with patch.object(pl, "_move_legend_below", return_value=Mock()) as below:
                self.assertEqual(pl._single_legend(fig, [ax], max_size=5), 1)
            self.assertEqual(
                below.call_args.kwargs, {"max_width": None, "max_height": None}
            )
        finally:
            plt.close(fig)

    def test_single_legend_ignores_ascii_legend_attribute_failure(self):
        class BadFigure:
            @property
            def _perf_ascii_legend(self):
                return None

            @_perf_ascii_legend.setter
            def _perf_ascii_legend(self, value):
                raise RuntimeError("read-only")

        labels = [f"group-{i}" for i in range(pl._ASCII_LEGEND_MAX + 1)]
        entries = {label: object() for label in labels}
        with patch.object(pl, "_ascii_canvas", return_value=True):
            self.assertEqual(pl._single_legend(BadFigure(), [], entries=entries), 0)

    def test_show_or_save_prints_ascii_legend_after_chart(self):
        events = []

        def show():
            events.append("show")

        def print_legend(_fig):
            events.append("legend")

        fig = object()
        with (
            patch.object(pl._plt, "show", side_effect=show),
            patch.object(pl, "_print_ascii_legend", side_effect=print_legend),
        ):
            self.assertIsNone(pl._show_or_save(fig, None))
            self.assertEqual(events, ["show", "legend"])
            events.clear()
            with patch.object(pl, "_ascii_canvas", return_value=True):
                self.assertIsNone(pl._show_or_save(fig, None))
            self.assertEqual(events, ["show", "legend"])
        with patch.object(pl, "_save_fig", return_value="/tmp/out.png") as save:
            self.assertEqual(pl._show_or_save(fig, "/tmp/out.png"), "/tmp/out.png")
        save.assert_called_once_with(fig, "/tmp/out.png")


class TestPlotCfg(unittest.TestCase):
    def test_defaults(self):
        perf.plot.config = None
        params = perf.plot.config
        self.assertEqual(params["figure.figsize"], (25, 20))
        self.assertTrue(params["axes.grid"])

    def test_flat_override(self):
        perf.plot.config = {"axes.grid": False}
        params = perf.plot.config
        self.assertFalse(params["axes.grid"])
        self.assertEqual(params["figure.figsize"], (25, 20))

    def test_nested_flattens(self):
        from perf.cfg import normalize_config

        self.assertEqual(
            normalize_config({"figure": {"figsize": [6, 4]}}),
            {"figure.figsize": [6, 4]},
        )

    def test_container_alternatives_flatten_to_a_column_list(self):
        from perf.cfg import normalize_config

        self.assertEqual(
            normalize_config(
                {
                    "code": [{"align": 1}, {"align": 16}],
                    "thread": [[{"affinity": "none", "priority": "normal"}]],
                }
            ),
            {
                "code.align": [1, 16],
                "thread.affinity": ["none"],
                "thread.priority": ["normal"],
            },
        )

    def test_single_element_list_unwraps(self):
        self.assertEqual(
            pl._flatten_list([16]),
            16,
        )
        self.assertEqual(
            pl._flatten_list([[0x200000]]),
            0x200000,
        )
        self.assertEqual(
            pl._flatten_list([1, 16]),
            [1, 16],
        )

    def test_figsize_list_becomes_tuple(self):
        perf.plot.config = {"figure": {"figsize": [6, 4]}}
        params = perf.plot.config
        self.assertEqual(params["figure.figsize"], (6, 4))

    def test_style_applied(self):
        with patch("perf.plot._plt.style.use") as use:
            perf.plot.config = {"style": "dark_background"}
            use.assert_called_once_with("dark_background")

    def test_rcparams_written(self):

        old = plt.rcParams["axes.grid"]
        try:
            perf.plot.config = {"axes.grid": False}
            self.assertFalse(plt.rcParams["axes.grid"])
        finally:
            plt.rcParams["axes.grid"] = old
            perf.plot.config = None


class TestPlotCliConfig(unittest.TestCase):
    @staticmethod
    def _cli():
        path = Path(__file__).resolve().parent.parent / "bin" / "perf-plot"
        loader = importlib.machinery.SourceFileLoader("perfcli", str(path))
        spec = importlib.util.spec_from_loader("perfcli", loader)
        module = importlib.util.module_from_spec(spec)
        loader.exec_module(module)
        return module

    def test_resolve_plot_config_overrides(self):
        cli = self._cli()
        args = Mock(config=None)
        config = cli._resolve_plot_config(
            args,
            [
                "--config.figure.figsize=[12,7]",
                "--config.style=dark_background",
                "--config.axes.grid=False",
            ],
        )
        self.assertEqual(config["figure"]["figsize"], [12, 7])
        self.assertEqual(config["style"], "dark_background")
        self.assertEqual(config["axes"]["grid"], False)

    def test_resolve_plot_config_shorthand(self):
        cli = self._cli()
        config = cli._resolve_plot_config(
            Mock(config=None),
            [
                "--style=dark_background",
                "--axes.grid=False",
                "--figure.figsize=[12,7]",
            ],
        )
        self.assertEqual(config["style"], "dark_background")
        self.assertEqual(config["axes"]["grid"], False)
        self.assertEqual(config["figure"]["figsize"], [12, 7])

    def test_resolve_plot_config_rejects_unknown(self):
        cli = self._cli()
        with self.assertRaises(SystemExit):
            cli._resolve_plot_config(Mock(config=None), ["--bogus=1"])
        with self.assertRaises(SystemExit) as ctx:
            cli._resolve_plot_config(Mock(config=None), ["--config.bogus=1"])
        self.assertIn("bogus", str(ctx.exception))

    def test_resolve_plot_config_file(self):
        import json

        cli = self._cli()
        with tempfile.NamedTemporaryFile("w", suffix=".json") as fh:
            json.dump({"style": "dark_background"}, fh)
            fh.flush()
            args = Mock(config=fh.name)
            config = cli._resolve_plot_config(args, [])
        self.assertEqual(config["style"], "dark_background")

    def test_resolve_plot_config_deep_merges_file_and_overrides(self):
        import json

        cli = self._cli()
        with tempfile.NamedTemporaryFile("w", suffix=".json") as fh:
            json.dump({"axes": {"grid": True, "spines": {"top": False}}}, fh)
            fh.flush()
            config = cli._resolve_plot_config(
                Mock(config=fh.name), ["--config.axes.grid=False"]
            )
        self.assertIs(config["axes"]["grid"], False)
        self.assertIs(config["axes"]["spines"]["top"], False)

    def test_resolve_plot_config_perfconfig_and_inline_json(self):
        cli = self._cli()
        with tempfile.NamedTemporaryFile("w", suffix=".perfconfig") as fh:
            fh.write("[plot]\nstyle = dark_background\naxes.grid = false\n")
            fh.flush()
            config = cli._resolve_plot_config(Mock(config=fh.name), [])
        self.assertEqual(config["style"], "dark_background")
        self.assertIs(config["axes"]["grid"], False)
        inline = cli._resolve_plot_config(Mock(config='{"logx": false}'), [])
        self.assertIs(inline["logx"], False)

    def test_generic_frame_reads_split_orientation(self):
        cli = self._cli()
        frame = cli.generic_frame(
            {
                "file": {"0": "a", "1": "b"},
                "cycles": {"0": 1.0, "1": 2.0},
            }
        )
        self.assertEqual(frame["file"].tolist(), ["a", "b"])
        self.assertEqual(frame["cycles"].tolist(), [1.0, 2.0])

    def test_csv_duration_values_are_converted_to_ns(self):
        cli = self._cli()
        df = cli.table_to_df(
            "file,name,mode,operations,duration_time\n"
            "a.out,func,latency,1,3.00ns\n"
            "a.out,func,latency,1,1.50us\n"
        )
        self.assertEqual(df["duration_time"].tolist(), [3.0, 1500.0])

    def test_log_scales_are_config_only(self):
        cli = self._cli()
        parser = cli._build_parser()
        with self.assertRaises(SystemExit):
            parser.parse_args(["--logx"])
        with self.assertRaises(SystemExit):
            parser.parse_args(["--logy"])
        args, unknown = parser.parse_known_args(
            ["--config.logx=true", "--config.logy=false"]
        )
        self.assertEqual(unknown, ["--config.logx=true", "--config.logy=false"])
        config = cli._resolve_plot_config(args, unknown)
        self.assertIs(config["logx"], True)
        self.assertIs(config["logy"], False)

    def test_resolve_plot_config_missing_file(self):
        cli = self._cli()
        with self.assertRaises(SystemExit) as ctx:
            cli._resolve_plot_config(Mock(config="/nonexistent/plot.json"), [])
        self.assertIn("cannot read --config", str(ctx.exception))

    def test_resolve_plot_config_non_object_file(self):

        cli = self._cli()
        with tempfile.NamedTemporaryFile("w", suffix=".json") as fh:
            fh.write("[1, 2]")
            fh.flush()
            with self.assertRaises(SystemExit) as ctx:
                cli._resolve_plot_config(Mock(config=fh.name), [])
        self.assertIn("JSON object", str(ctx.exception))

    def test_plot_config_round_trip(self):
        cli = self._cli()
        args = Mock(config=None)
        config = cli._resolve_plot_config(args, ["--config.axes.grid=False"])
        perf.plot.config = config
        params = perf.plot.config
        self.assertFalse(params["axes.grid"])

    def test_flow_config_is_rejected(self):
        cli = self._cli()
        with self.assertRaises(SystemExit) as ctx:
            cli._resolve_plot_config(Mock(config=None), ["--config.cfg=emulated"])
        self.assertIn("unknown plot config", str(ctx.exception))

    def test_type_is_a_top_level_perfconfig_option(self):

        cli = self._cli()
        with tempfile.NamedTemporaryFile("w", suffix=".perfconfig") as fh:
            fh.write("[plot]\ntype = bar\n")
            fh.flush()
            argv = cli.apply_perfconfig(cli._build_parser(), [], config_path=fh.name)
        self.assertIn("--type=bar", argv)

    def test_non_style_perfconfig_keys_are_ignored(self):
        cli = self._cli()
        with tempfile.NamedTemporaryFile("w", suffix=".perfconfig") as fh:
            fh.write(
                "[plot]\nevent = [auto/operations]\nsort-by = -cycles\n"
                "sort_by = -cycles\nlogy = true\n"
            )
            fh.flush()
            config = cli._resolve_plot_config(Mock(config=fh.name), [])
        self.assertIs(config["logy"], True)
        self.assertNotIn("event", config)
        self.assertNotIn("sort-by", config)
        self.assertNotIn("sort_by", config)

    def test_type_is_not_a_plot_config_key(self):
        cli = self._cli()
        with self.assertRaises(SystemExit) as ctx:
            cli._resolve_plot_config(Mock(config=None), ["--config.type=auto"])
        self.assertIn("type", str(ctx.exception))
        self.assertTrue(cli._has_auto([[["auto"]]]))
        self.assertTrue(cli._has_auto([[["auto"], ["line"]]]))
        self.assertTrue(cli._has_auto([["auto"]]))
        self.assertFalse(cli._has_auto([[["ecdf"]]]))
        self.assertFalse(cli._has_auto([["ecdf"]]))

    def test_flow_cli_helpers(self):
        cli = self._cli()
        self.assertTrue(cli._flow_only([[["cfg"]]]))
        self.assertTrue(cli._flow_only([["cfg"]]))
        self.assertFalse(cli._flow_only([[["ecdf"]]]))
        self.assertFalse(cli._flow_only([["ecdf"]]))
        self.assertFalse(cli._flow_only([[["cfg", "line"]]]))
        self.assertFalse(cli._flow_only([["cfg", "line"]]))
        df = pd.DataFrame({"assembly-intel": ["nop"], "size": [1]})
        message = cli._flow_requirement(df, True)
        self.assertIn("address, size, and assembly", message)
        self.assertIn("missing: address", message)
        self.assertIsNone(cli._flow_requirement(df, False))
        self.assertIsNone(cli._flow_requirement(pd.DataFrame({"cycles": [1]}), True))
        with self.assertRaises(SystemExit) as ctx:
            cli._require_flow(df)
        self.assertIn("missing: address", str(ctx.exception))
        complete = pd.DataFrame(
            {
                "address": [0x1000],
                "size": [1],
                "assembly-intel": ["nop"],
            }
        )
        cli._require_flow(complete)
        with self.assertRaises(SystemExit) as ctx:
            cli._require_flow(pd.DataFrame({"encoding": ["90"]}))
        self.assertIn("missing: address, size", str(ctx.exception))

    def test_unknown_type_reports_plot_requirements(self):
        cli = self._cli()
        args = cli._build_parser().parse_args(["-t", "c"])
        args.paths = []
        args.data = None
        args.unknown = []
        with patch.object(cli, "load", return_value=pd.DataFrame({"index": [0]})):
            with self.assertRaises(SystemExit) as ctx:
                cli.main(args)
        message = str(ctx.exception)
        self.assertIn("unknown chart 'c'", message)
        self.assertIn("available plot types", message)
        self.assertIn("cfg: requires", message)

    def test_missing_metrics_reports_plot_requirements(self):
        cli = self._cli()
        args = cli._build_parser().parse_args(["-t", "ecdf"])
        args.paths = []
        args.data = None
        args.unknown = []
        with patch.object(cli, "load", return_value=pd.DataFrame({"index": [0]})):
            with self.assertRaises(SystemExit) as ctx:
                cli.main(args)
        message = str(ctx.exception)
        self.assertIn("no metric columns found in data", message)
        self.assertIn("available plot types", message)
        self.assertIn("requires a metric column", message)

    def test_flow_records_include_edge_labels(self):
        cli = self._cli()
        df = pd.DataFrame(
            {"address": [0x1000, 0x1002], "assembly-intel": ["nop", "ret"]}
        )
        df.attrs["flow_graph"] = {
            "nodes": [
                {"id": 0x1000, "label": "start"},
                {"id": 0x1002, "label": "end"},
            ],
            "edges": [{"source": 0x1000, "target": 0x1002, "kind": "jump"}],
            "entry": 0x1000,
        }
        records = cli._flow_records(df)
        self.assertEqual(records[0]["source_label"], "start")
        self.assertEqual(records[0]["target_label"], "end")

    def test_main_plots_mixed_files_with_auto_type_as_cfg(self):
        import json

        cli = self._cli()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "bench.json").write_text(
                json.dumps(
                    {
                        "file": {"0": "a.out"},
                        "name": {"0": "func"},
                        "mode": {"0": "latency"},
                        "operations": {"0": 1},
                        "duration_time": {"0": 10.0},
                    }
                )
            )
            (root / "cfg.json").write_text(
                json.dumps(
                    {
                        "index": {"0": 0},
                        "address": {"0": 0x401000},
                        "size": {"0": 1},
                        "encoding": {"0": "c3"},
                        "assembly-intel": {"0": "ret"},
                    }
                )
            )
            args = cli._build_parser().parse_args([])
            args.paths = [tmp]
            args.data = None
            args.unknown = []
            with (
                patch.object(cli, "_stdin_has_data", return_value=False),
                patch.object(cli.perf, "plot") as plot,
            ):
                cli.main(args)

        def _norm(rows):
            try:
                return tuple(tuple(tuple(col) for col in row) for row in rows)
            except Exception:
                return tuple(rows)

        chart_types = {_norm(call.args[1]) for call in plot.call_args_list}
        self.assertEqual(plot.call_count, 1)
        self.assertEqual(chart_types, {((("cfg",),),)})
        self.assertIsNone(plot.call_args_list[0].args[2])


class TestBackendSelection(unittest.TestCase):
    def test_window_backend_checks_adapter_modules(self):
        def spec(name):
            return object() if name == "PyQt6" else None

        with patch.object(pl, "find_spec", side_effect=spec):
            self.assertTrue(pl._window_backend_available("qtagg"))
            self.assertFalse(pl._window_backend_available("wxagg"))
        self.assertTrue(pl._window_backend_available("macosx"))

    def test_inline_backend_is_left_alone(self):
        import matplotlib

        with patch.object(
            matplotlib,
            "get_backend",
            return_value="module://matplotlib_inline.backend_inline",
        ):
            with patch.object(matplotlib, "use") as use:
                importlib.reload(pl)
                try:
                    pl._ensure_backend()
                except Exception:
                    pass
        use.assert_not_called()

    def test_console_backend_prefers_sixel_when_terminal_supports_it(self):

        import matplotlib

        env = {
            "TERM": "xterm-256color",
            "TERM_PROGRAM": "any-terminal",
            "LC_TERMINAL": "",
        }
        pl._terminal_capabilities.cache_clear()
        self.addCleanup(pl._terminal_capabilities.cache_clear)
        with patch.dict(os.environ, env, clear=True):
            with (
                patch.object(pl, "_stdout_isatty", return_value=True),
                patch.object(pl, "_query_sixel_support", return_value=True),
                patch.object(pl, "_module_available", return_value=True),
                patch.object(pl.shutil, "which", return_value="/usr/bin/convert"),
                patch.object(matplotlib, "get_backend", return_value="Agg"),
                patch.object(matplotlib, "use") as use,
            ):
                pl._ensure_backend()
        use.assert_called_once_with("module://matplotlib-backend-sixel", force=True)

    def test_console_backend_falls_back_to_ascii_without_sixel(self):

        import matplotlib

        env = {
            "TERM": "xterm-256color",
            "TERM_PROGRAM": "tmux",
            "LC_TERMINAL": "",
        }
        with patch.dict(os.environ, env, clear=True):
            with (
                patch.object(pl, "_module_available", return_value=True),
                patch.object(matplotlib, "get_backend", return_value="Agg"),
                patch.object(matplotlib, "use") as use,
            ):
                pl._ensure_backend()
        use.assert_called_once_with("module://mpl_ascii", force=True)

    def test_console_backend_falls_back_to_agg_without_terminal_backends(self):

        import matplotlib

        env = {"TERM": "xterm-256color", "TERM_PROGRAM": "tmux", "LC_TERMINAL": ""}
        with patch.dict(os.environ, env, clear=True):
            with (
                patch.object(pl, "_module_available", return_value=False),
                patch.object(matplotlib, "get_backend", return_value="Agg"),
                patch.object(matplotlib, "use") as use,
            ):
                pl._ensure_backend()
        use.assert_called_once_with("Agg", force=True)

    def test_terminal_capabilities(self):

        pl._terminal_capabilities.cache_clear()
        self.addCleanup(pl._terminal_capabilities.cache_clear)
        env = {"TERM": "xterm-256color", "TERM_PROGRAM": "", "LC_TERMINAL": ""}
        with patch.dict(os.environ, env, clear=True):
            with (
                patch.object(pl, "_stdout_isatty", return_value=True),
                patch.object(pl, "_query_sixel_support", return_value=True),
            ):
                self.assertTrue(pl._terminal_supports_sixel())
                self.assertTrue(pl._terminal_supports_ascii())
        env = {"TERM": "dumb", "TERM_PROGRAM": "", "LC_TERMINAL": ""}
        with patch.dict(os.environ, env, clear=True):
            self.assertFalse(pl._terminal_supports_sixel())
            self.assertFalse(pl._terminal_supports_ascii())

    def test_sixel_capability_is_cached(self):
        pl._terminal_capabilities.cache_clear()
        self.addCleanup(pl._terminal_capabilities.cache_clear)
        with (
            patch.object(pl, "_stdout_isatty", return_value=True),
            patch.object(pl, "_query_sixel_support", return_value=True) as query,
        ):
            self.assertTrue(pl._terminal_supports_sixel())
            self.assertTrue(pl._terminal_supports_sixel())
        query.assert_called_once()

    def test_da1_reports_sixel_capability(self):
        self.assertTrue(pl._da1_supports_sixel(b"\x1b[?62;4;6;22c"))
        self.assertFalse(pl._da1_supports_sixel(b"\x1b[?62;6;22c"))
        self.assertFalse(pl._da1_supports_sixel(b"not a response"))

    def test_explicit_backend_uses_matplotlib_name(self):
        import matplotlib

        with patch.object(matplotlib, "use") as use:
            pl._ensure_backend("qtagg")
        use.assert_called_once_with("qtagg", force=True)

    def test_named_backends_expand_to_modules(self):
        import matplotlib

        for name, expected in (
            ("sixel", "module://matplotlib-backend-sixel"),
            ("ascii", "module://mpl_ascii"),
        ):
            with self.subTest(backend=name):
                with patch.object(matplotlib, "use") as use:
                    pl._ensure_backend(name)
                use.assert_called_once_with(expected, force=True)

    def test_invalid_backend_raises(self):
        import matplotlib

        with patch.object(matplotlib, "use", side_effect=RuntimeError("nope")):
            with self.assertRaises(ValueError) as ctx:
                pl._ensure_backend("bogus")
        self.assertIn("cannot use matplotlib backend 'bogus'", str(ctx.exception))

    def test_ascii_backend_detection(self):
        self.assertTrue(pl._is_ascii_backend("module://mpl_ascii"))
        self.assertFalse(pl._is_ascii_backend("agg"))

    def test_ascii_plot_keeps_legend(self):

        df = pd.DataFrame(
            {
                "name": ["a", "a", "b", "b"],
                "cycles": [1, 2, 3, 4],
            }
        )
        with (
            patch.object(pl, "_ensure_backend", return_value="module://mpl_ascii"),
            patch.object(pl, "_show_or_save", return_value=None),
        ):
            pl.plot(df, ["line"], ["cycles"], groupby=["name"])
        fig = plt.gcf()
        self.assertEqual(len(fig.legends), 1)
        labels = [text.get_text() for text in fig.legends[0].get_texts()]
        self.assertEqual(labels, ["a", "b"])

    def test_ascii_distribution_plots_keep_legend_names(self):

        df = pd.DataFrame(
            {
                "name": ["a"] * 8 + ["b"] * 8,
                "samples": list(range(8)) * 2,
                "cycles": list(range(8)) * 2,
            }
        )
        for chart in ("ecdf", "hist", "kde"):
            with self.subTest(chart=chart):
                try:
                    with (
                        patch.object(
                            pl, "_ensure_backend", return_value="module://mpl_ascii"
                        ),
                        patch.object(pl, "_show_or_save", return_value=None),
                    ):
                        pl.plot(df, [chart], ["cycles"], groupby=["name"])
                    fig = plt.gcf()
                    self.assertEqual(len(fig.legends), 1)
                    labels = [text.get_text() for text in fig.legends[0].get_texts()]
                    self.assertEqual(labels, ["a", "b"])
                finally:
                    plt.close("all")

    def test_ascii_categorical_plots_keep_group_names(self):

        df = pd.DataFrame(
            {
                "name": ["a"] * 8 + ["b"] * 8,
                "samples": list(range(8)) * 2,
                "cycles": list(range(8)) * 2,
            }
        )
        for chart in ("bar", "box", "violin"):
            with self.subTest(chart=chart):
                try:
                    with (
                        patch.object(
                            pl, "_ensure_backend", return_value="module://mpl_ascii"
                        ),
                        patch.object(pl, "_show_or_save", return_value=None),
                    ):
                        pl.plot(df, [chart], ["cycles"], groupby=["name"])
                    fig = plt.gcf()
                    self.assertEqual(len(fig.legends), 1)
                    labels = [text.get_text() for text in fig.legends[0].get_texts()]
                    self.assertEqual(labels, ["a", "b"])
                finally:
                    plt.close("all")

    def test_ascii_prepare_sanitizes_artists(self):
        import numpy as np

        fig, ax = plt.subplots()
        try:
            line = ax.plot([float("-inf"), 1, 2], [0, 0.5, 1])[0]
            coll = LineCollection([[(0, 0), (1, 1)]])
            ax.add_collection(coll)
            zero = plt.Rectangle((0, 0), 0, 0)
            ax.add_patch(zero)
            ax.legend([line], ["a"])
            fig.legend([line], ["a"])
            with patch.object(coll, "get_segments", return_value=[np.empty((0, 2))]):
                pl._ascii_prepare(fig)
            self.assertTrue(np.isfinite(line.get_xdata()).all())
            self.assertEqual(len(ax.collections), 0)
            self.assertNotIn(zero, ax.patches)
            self.assertIsNone(ax.get_legend())
            self.assertEqual(len(fig.legends), 0)
        finally:
            plt.close(fig)


class TestPlotValidation(unittest.TestCase):
    def _df(self):
        return pd.DataFrame({"name": ["a", "a"], "cycles": [1, 2]})

    def test_unknown_event_raises(self):
        with self.assertRaises(KeyError):
            pl.plot(self._df(), event=["nope"])

    def test_cfg_without_structural_columns_raises(self):
        df = pd.DataFrame({"latency": [1.0, 2.0]})
        with self.assertRaisesRegex(ValueError, "address, size, and assembly"):
            pl.plot(df, type="cfg", output="/tmp/test_cfg_missing.json")

    def test_cfg_with_assembly_only_raises(self):
        df = pd.DataFrame({"assembly-intel": ["nop", "ret"]})
        with self.assertRaisesRegex(ValueError, "address, size, and assembly"):
            pl.plot(df, type="cfg", output="/tmp/test_cfg_missing.json")

    def test_unknown_rcparam_raises(self):
        with (
            patch.object(pl, "_ensure_backend", return_value="Agg"),
            self.assertRaises(KeyError),
        ):
            pl.plot(
                self._df(),
                event=["cycles"],
                config={"bogus_rc_param_xyz": 1},
            )

    def test_bogus_xaxis_raises(self):
        with self.assertRaises(KeyError):
            pl._xaxis(self._df(), "bogus")

    def test_nonnegative_sd_garbage(self):
        self.assertEqual(pl._nonnegative_sd(pd.Series(["a"])), (0.0, 0.0))
        self.assertEqual(pl._nonnegative_sd(pd.Series([float("nan")])), (0.0, 0.0))

    def test_resolve_plot_paths(self):
        paths = pl._resolve_plot_paths("o.png", [["line"], ["scatter"]])
        self.assertEqual(len(paths), 2)


class TestPlotThreadSafety(unittest.TestCase):
    def test_plot_calls_are_serialized(self):
        active = {"n": 0, "peak": 0}
        lock = threading.Lock()

        def fake_options(_config=None):
            with lock:
                active["n"] += 1
                active["peak"] = max(active["peak"], active["n"])
            time.sleep(0.05)
            with lock:
                active["n"] -= 1
            raise RuntimeError("stop")

        def worker():
            try:
                pl.plot(pd.DataFrame({"cycles": [1.0]}))
            except RuntimeError:
                pass

        with (
            patch.object(pl, "_ensure_backend"),
            patch.object(pl, "_plot_options", side_effect=fake_options),
        ):
            threads = [threading.Thread(target=worker) for _ in range(2)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(timeout=10)
        self.assertEqual(active["peak"], 1)


class _PlotTestBase(unittest.TestCase):
    def setUp(self):

        pl._ensure_backend("Agg")
        patcher = patch.object(pl, "_ensure_backend", return_value="Agg")
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(plt.close, "all")

    def _df(self):
        return pd.DataFrame(
            {
                "name": ["a", "a", "b", "b"],
                "samples": [0, 1, 0, 1],
                "cycles": [10.0, 20.0, 30.0, 40.0],
            }
        )


class TestPlotDataResolution(_PlotTestBase):
    @patch("perf.plot._plt.show")
    def test_filter_is_applied_before_plotting(self, mock_show):
        df = self._df()
        filtered = df[df["cycles"] > 15]
        with patch("perf.data.query", return_value=filtered) as query:
            pl.plot(df, ["line"], ["cycles"], filter="cycles > 15")
        query.assert_called_once_with(df, "cycles > 15")
        self.assertEqual(mock_show.call_count, 1)

    @patch("perf.plot._plt.show")
    def test_missing_event_falls_back_to_metric_columns(self, mock_show):

        df = self._df()
        pl.plot(df, ["line"])
        self.assertEqual(plt.gcf().axes[0].get_ylabel(), "cycles")

    @patch("perf.plot._plt.show")
    def test_xaxis_values_are_sorted_stably(self, mock_show):
        df = pd.DataFrame(
            {
                "name": ["a", "a", "a", "a"],
                "samples": [3, 1, 2, 0],
                "cycles": [30.0, 10.0, 20.0, 0.0],
            }
        )
        seen = []
        orig = pl._CHART["line"]
        pl._CHART["line"] = lambda data, *a, **k: seen.append(data.copy())
        try:
            pl.plot(df, ["line"], ["cycles"], xaxis="samples")
        finally:
            pl._CHART["line"] = orig
        self.assertEqual(seen[0]["samples"].tolist(), [0, 1, 2, 3])
        self.assertEqual(seen[0]["cycles"].tolist(), [0.0, 10.0, 20.0, 30.0])

    @patch("perf.plot._plt.show")
    def test_expression_axes_are_materialized(self, mock_show):

        df = self._df()
        pl.plot(df, ["line"], ["cycles"], xaxis="samples * 2", yaxis="cycles + 1")
        ax = plt.gcf().axes[0]
        self.assertEqual(ax.get_xlabel(), "samples * 2")
        self.assertEqual(ax.get_ylabel(), "cycles + 1")

    def test_plot_rejects_unknown_xaxis(self):
        with patch("perf.plot._plt.show"):
            with self.assertRaises(KeyError):
                pl.plot(self._df(), ["line"], ["cycles"], xaxis="nope")

    def test_default_xaxis_candidates(self):
        time_df = pd.DataFrame({"time": [1.0, 2.0], "cycles": [1, 2]})
        self.assertEqual(pl._xaxis(time_df).tolist(), [1.0, 2.0])
        indexed = pd.DataFrame({"cycles": [1, 2]}, index=pd.Index([4, 5], name="idx"))
        self.assertEqual(pl._xaxis(indexed).tolist(), [4, 5])
        plain = pd.DataFrame({"cycles": [1, 2]})
        self.assertEqual(list(pl._xaxis(plain)), [0, 1])

    def test_yaxis_none_returns_event(self):
        df = self._df()
        self.assertEqual(pl._yaxis(df, None, "cycles"), "cycles")
        self.assertEqual(pl._yaxis(df, "cycles", "other"), "cycles")

    def test_resolve_x_series_column_and_alias(self):
        from perf.arch import x86_64

        df = pd.DataFrame({"data.rdi": [1, 2], "cycles": [3, 4]})
        self.assertEqual(pl._resolve_x_series(df, "cycles").tolist(), [3, 4])
        with patch.object(pl, "get_arch", return_value=x86_64):
            alias = pl._resolve_x_series(df, "data.arg0")
            self.assertEqual(alias.tolist(), [1, 2])
            self.assertEqual(alias.name, "data.arg0")
            swapped = pd.DataFrame({"data.arg0": [1, 2], "cycles": [3, 4]})
            self.assertEqual(pl._resolve_x_series(swapped, "data.rdi").tolist(), [1, 2])
            prefixed = df.rename(columns={"data.rdi": "data.RDI"})
            self.assertEqual(
                pl._resolve_x_series(prefixed, "data.arg0").tolist(), [1, 2]
            )

    def test_resolve_x_series_data_and_config_attributes(self):
        df = pd.DataFrame({"cycles": [1, 2]})
        df.attrs["data"] = {"reg": {"rdi": 5}, "mem": {}}
        df.attrs["config"] = {"dcache": {"L1": {"hit_rate": 100}}}
        self.assertEqual(pl._resolve_x_series(df, "data.rdi").tolist(), [5, 5])
        cfg = pl._resolve_x_series(df, "config.dcache.L1.hit_rate")
        self.assertEqual(cfg.tolist(), [100, 100])

    def test_resolve_x_series_evaluates_expressions(self):
        df = self._df()
        result = pl._resolve_x_series(df, "cycles / 10")
        self.assertEqual(result.tolist(), [1.0, 2.0, 3.0, 4.0])

    def test_resolve_x_series_raises_on_unknown(self):
        with self.assertRaises(KeyError):
            pl._resolve_x_series(self._df(), "missing")

    def test_data_reg_name_and_canonicalization(self):
        from perf.arch import x86_64

        self.assertEqual(pl._data_reg_name("data.rdi"), "rdi")
        self.assertIsNone(pl._data_reg_name("data.0x10"))
        self.assertIsNone(pl._data_reg_name("data.reg.rdi"))
        self.assertIsNone(pl._data_reg_name("data.mem.0x10"))
        self.assertIsNone(pl._data_reg_name("cycles"))
        self.assertIsNone(pl._data_reg_name(None))
        with patch.object(pl, "get_arch", return_value=x86_64):
            self.assertEqual(pl._canonical_data_col("data.arg0"), "data.rdi")
        self.assertEqual(pl._canonical_data_col("cycles"), "cycles")

    def test_alias_data_columns_adds_register_aliases(self):
        from perf.arch import x86_64

        df = pd.DataFrame({"data.arg0": [7, 8], "data.0x10": [1, 2]})

        class _FrameView:
            columns = ["data.arg0", "data.0x10"]

            def __getitem__(self, column):
                return df[column]

        with patch.object(pl, "get_arch", return_value=x86_64):
            aliases = pl._alias_data_columns(_FrameView())
        self.assertEqual(aliases["data.rdi"].tolist(), [7, 8])
        self.assertEqual(aliases["rdi"].tolist(), [7, 8])
        self.assertNotIn("data.arg0", aliases)
        self.assertNotIn("data.0x10", aliases)

    def test_alias_data_columns_offers_arg_and_register_names(self):
        from perf.arch import x86_64

        df = pd.DataFrame({"data.rdi": [1, 2]})
        with patch.object(pl, "get_arch", return_value=x86_64):
            aliases = pl._alias_data_columns(df)
        self.assertIn("data.arg0", aliases)
        self.assertIn("rdi", aliases)
        self.assertEqual(aliases["data.arg0"].tolist(), [1, 2])

    def test_materialize_axis(self):
        df = self._df()
        self.assertIs(pl._materialize_axis(df, "cycles"), df)
        out = pl._materialize_axis(df, "cycles * 2")
        self.assertIn("cycles * 2", out.columns)
        self.assertEqual(out["cycles * 2"].tolist(), [20.0, 40.0, 60.0, 80.0])
        with self.assertRaises(KeyError):
            pl._materialize_axis(df, "nope")

    def test_groupby_string_and_wildcard_expansion(self):
        df = self._df().assign(file=["f"] * 4, **{"data.rdi": [1, 1, 2, 2]})
        out, keys = pl._resolve_group_keys(df, "file, data.*")
        self.assertEqual(keys, ["file", "data.rdi"])
        self.assertEqual(list(out.columns), list(df.columns))

    def test_groupby_index_name_is_reset(self):
        df = self._df().set_index("name")
        out, keys = pl._resolve_group_keys(df, ["name"])
        self.assertIn("name", out.columns)
        self.assertEqual(keys, ["name"])

    def test_ensure_group_uses_vectorized_grouping_for_many_rows(self):
        df = pd.DataFrame(
            {
                "file": ["f"] * 120,
                "name": ["a", "b"] * 60,
                "mode": ["latency"] * 120,
                "cycles": range(120),
            }
        )
        out, label = pl.ensure_group(df, ["file", "name"])
        self.assertEqual(label, "file/name")
        self.assertEqual(out[label].nunique(), 2)
        self.assertEqual(out[label].tolist()[:2], ["f/a", "f/b"])

    def test_ensure_group_keeps_existing_combined_column(self):
        df = self._df().assign(
            file=["f", "f", "g", "g"], **{"file/name": ["x", "x", "y", "y"]}
        )
        out, label = pl.ensure_group(df, ["file", "name"])
        self.assertEqual(label, "file/name")
        self.assertEqual(out[label].tolist(), ["x", "x", "y", "y"])

    def test_ensure_group_falls_back_when_grouping_fails(self):
        df = self._df().assign(file=["f"] * 4)
        with patch("pandas.Series.nunique", side_effect=RuntimeError("boom")):
            out, label = pl.ensure_group(df, ["file", "name"])
        self.assertEqual(label, "file/name")
        self.assertEqual(out[label].tolist(), ["f/a", "f/a", "f/b", "f/b"])

    def test_ensure_group_normalizes_blank_and_repeated_separators(self):
        df = pd.DataFrame(
            {
                "file": ["a/", None, "b", "c"],
                "name": ["", "b", "", None],
                "cycles": [1, 2, 3, 4],
            }
        )
        out, label = pl.ensure_group(df, ["file", "name"])
        self.assertEqual(label, "file/name")
        self.assertEqual(out[label].tolist(), ["a", "b", "b", "c"])

    def test_group_series_cleans_missing_values(self):
        series = pd.Series(["a", None, "nan", "None", "", "b"])
        self.assertEqual(
            _data._group_series(series).tolist(), ["a", "", "", "", "", "b"]
        )
        self.assertEqual(_data._group_series(pd.Series([1, 2])).tolist(), ["1", "2"])


class TestPlotAutoEvents(_PlotTestBase):
    def _events_df(self):
        return pd.DataFrame(
            {
                "name": ["a", "a", "b", "b"],
                "samples": [0, 1, 0, 1],
                "cycles": [10.0, 20.0, 30.0, 40.0],
                "instructions": [20.0, 30.0, 40.0, 50.0],
                "operations": [1, 2, 1, 2],
                "flag": [True, False, True, False],
            }
        )

    @patch("perf.plot._plt.show")
    def test_plot_uses_configured_auto_event(self, mock_show):
        with patch.object(pl._cfg, "perfconfig_list", return_value=["auto/operations"]):
            pl.plot(self._events_df(), ["line"])
        axes = [ax for ax in plt.gcf().axes if ax.get_visible()]
        self.assertEqual(
            [ax.get_ylabel() for ax in axes],
            ["cycles/operations", "instructions/operations"],
        )
        self.assertEqual(mock_show.call_count, 1)

    def test_plot_rejects_empty_auto_event(self):
        with self.assertRaisesRegex(KeyError, "no metric columns found"):
            pl.plot(
                pd.DataFrame({"name": ["a"]}),
                ["line"],
                event=["auto/operations"],
            )

    def test_coerce_bool_event_columns(self):
        df = pd.DataFrame(
            {
                "flag": [True, False],
                "status": ["true", "FALSE"],
                "text": ["yes", "no"],
                "empty": [float("nan"), float("nan")],
            }
        )
        out = pl._coerce_bool_event_columns(
            df, ["flag", "status", "text", "empty", "missing"]
        )
        self.assertEqual(out["flag"].tolist(), [1.0, 0.0])
        self.assertEqual(out["status"].tolist(), [1.0, 0.0])
        self.assertEqual(out["text"].tolist(), ["yes", "no"])
        self.assertTrue(out["empty"].isna().all())

    @patch("perf.plot._plt.show")
    def test_plot_accepts_boolean_event_column(self, mock_show):
        df = self._events_df()[["name", "samples", "cycles", "flag"]]
        pl.plot(df, ["line"], event=["flag"])
        axes = [ax for ax in plt.gcf().axes if ax.get_visible()]
        self.assertEqual([ax.get_ylabel() for ax in axes], ["flag"])
        mock_show.assert_called_once()


class TestPlotConfigHelpers(_PlotTestBase):
    def test_split_config_from_dict_and_object(self):
        from types import SimpleNamespace

        base = {
            "figure.figsize": (25, 20),
            "axes.spines.top": False,
            "axes.spines.right": False,
            "grid.color": "gray",
            "grid.alpha": 0.5,
            "grid.linestyle": "--",
            "axes.grid": True,
        }
        flat, style = pl._split_config(
            {"logx": True, "backend": "agg", "style": "dark_background", "a.b": 1}
        )
        self.assertEqual(flat, {**base, "a.b": 1})
        self.assertEqual(style, "dark_background")
        flat, style = pl._split_config(SimpleNamespace(logy=True, backend="agg"))
        self.assertEqual(flat, base)
        self.assertEqual(style, "dark_background")
        flat, _style = pl._split_config(
            {
                "event": ["cycles"],
                "sort-by": "-cycles",
                "sort_by": "-cycles",
                "type": "ecdf",
                "group-by": "name",
                "axes.grid": False,
            }
        )
        for key in ("event", "sort-by", "sort_by", "type", "group-by"):
            self.assertNotIn(key, flat)

    def test_config_backend_and_flags(self):
        from types import SimpleNamespace

        from perf.cfg import plot_backend, plot_flag

        self.assertEqual(plot_backend({"backend": "agg"}), "agg")
        self.assertEqual(plot_backend({}), "auto")
        self.assertEqual(plot_backend(SimpleNamespace(backend="sixel")), "sixel")
        self.assertTrue(plot_flag({"logx": 1}, "logx"))
        self.assertTrue(plot_flag({}, "logx"))
        self.assertFalse(plot_flag({}, "logy"))
        self.assertTrue(plot_flag(SimpleNamespace(logy=True), "logy"))
        with self.assertRaises(ValueError):
            plot_flag({}, "bogus")

    def test_flatten_helpers(self):
        from perf import cfg as cg

        self.assertTrue(cg._has_dict([1, {"a": 1}]))
        self.assertFalse(cg._has_dict([1, 2]))
        self.assertEqual(cg._dict_entries({"a": 1}), [{"a": 1}])
        self.assertEqual(cg._dict_entries([[{"a": 1}], {"b": 2}]), [{"a": 1}, {"b": 2}])
        out = {"x": 1}
        cg._add_flat(out, "x", 2)
        cg._add_flat(out, "x", 3)
        self.assertEqual(out["x"], [1, 2, 3])
        cg._add_flat(out, "new", 1)
        self.assertEqual(out["new"], [1])
        self.assertEqual(
            cg._flatten_config("", {"a": [{"b": 1}, {"b": 2}]}, {}), {"a.b": [1, 2]}
        )

    def test_set_rcparams_converts_figsize(self):

        old = plt.rcParams["figure.figsize"]
        try:
            pl._set_rcparams({"figure.figsize": [6, 4]})
            self.assertEqual(tuple(plt.rcParams["figure.figsize"]), (6, 4))
        finally:
            plt.rcParams["figure.figsize"] = old

    def test_plot_cfg_and_options_apply_style(self):

        old_grid = plt.rcParams["axes.grid"]
        try:
            with patch("perf.plot._plt.style.use") as use:
                params = pl._plot_cfg({"style": "dark_background", "axes.grid": False})
                self.assertEqual(params["style"], "dark_background")
                self.assertFalse(params["axes.grid"])
                use.assert_called_once_with("dark_background")
            with patch("perf.plot._plt.style.use") as use:
                logx, logy = pl._plot_options(
                    {"style": "dark_background", "logx": True}
                )
                use.assert_called_once_with("dark_background")
            self.assertTrue(logx)
            self.assertFalse(logy)
        finally:
            plt.rcParams["axes.grid"] = old_grid

    def test_plot_config_object_is_callable(self):

        config = pl.PlotConfig()
        config.config = {"axes.grid": False}
        self.assertFalse(config.config["axes.grid"])
        with patch("perf.plot._plt.show"):
            config(self._df(), ["line"], ["cycles"])
        plt.close("all")
        config.config = None

    def test_plot_config_call_forwards_behavior_config(self):
        config = pl.PlotConfig()
        try:
            config.config = {"logx": True, "backend": "agg", "axes.grid": False}
            with patch.object(pl, "plot") as plot:
                config(object())
            forwarded = plot.call_args.kwargs["config"]
            self.assertTrue(forwarded["logx"])
            self.assertEqual(forwarded["backend"], "agg")
            self.assertFalse(forwarded["axes.grid"])
        finally:
            config.config = None

    def test_figsize_falls_back_for_invalid_values(self):
        with patch.object(pl._plt, "rcParams", {"figure.figsize": None}):
            self.assertEqual(pl._figsize(), (25.0, 20.0))
        with patch.object(pl._plt, "rcParams", {"figure.figsize": (0, -1)}):
            self.assertEqual(pl._figsize(), (25.0, 20.0))
        with patch.object(pl._plt, "rcParams", {"figure.figsize": ("a", "b")}):
            self.assertEqual(pl._figsize(), (25.0, 20.0))

    def test_available_inches_guards(self):

        self.assertIsNone(pl._available_inches("/tmp/out.png"))
        with patch.object(sys.stdout, "isatty", return_value=False):
            self.assertIsNone(pl._available_inches(None))
        with (
            patch.object(sys.stdout, "isatty", return_value=True),
            patch("os.get_terminal_size", side_effect=OSError("no tty")),
        ):
            self.assertIsNone(pl._available_inches(None))
        with (
            patch.object(sys.stdout, "isatty", return_value=True),
            patch("os.get_terminal_size", return_value=(0, 0)),
        ):
            self.assertIsNone(pl._available_inches(None))
        with (
            patch.object(sys.stdout, "isatty", return_value=True),
            patch("os.get_terminal_size", return_value=(100, 40)),
        ):
            width, height = pl._available_inches(None)
        self.assertGreater(width, 0)
        self.assertGreater(height, 0)


class TestPlotSamplingAndDuration(_PlotTestBase):
    def _capture_plot_size(self, df, chart):
        seen = []
        orig = pl._CHART[chart]
        pl._CHART[chart] = lambda data, *a, **k: seen.append(len(data))
        try:
            with patch("perf.plot._plt.show"):
                pl.plot(df, [chart], ["cycles"])
        finally:
            pl._CHART[chart] = orig
        return seen[-1]

    def test_swarm_is_capped_at_1000(self):
        df = self._df().loc[[0, 1, 2, 3] * 300].reset_index(drop=True)
        df["cycles"] = range(len(df))
        self.assertLessEqual(self._capture_plot_size(df, "swarm"), 1000)

    def test_strip_is_capped_at_2000(self):
        df = self._df().loc[[0, 1, 2, 3] * 600].reset_index(drop=True)
        df["cycles"] = range(len(df))
        self.assertLessEqual(self._capture_plot_size(df, "strip"), 2000)

    def test_violin_is_capped_at_5000(self):
        df = self._df().loc[[0, 1, 2, 3] * 1300].reset_index(drop=True)
        df["cycles"] = range(len(df))
        self.assertLessEqual(self._capture_plot_size(df, "violin"), 5000)

    def test_default_chart_cap_samples_per_group(self):
        df = pd.DataFrame(
            {
                "name": ["a"] * 6000 + ["b"] * 6000,
                "samples": list(range(6000)) * 2,
                "cycles": range(12000),
            }
        )
        self.assertEqual(self._capture_plot_size(df, "line"), 10000)

    def test_ungrouped_sampling_failure_is_ignored(self):
        df = pd.DataFrame(
            {
                "samples": list(range(10001)),
                "cycles": range(10001),
            }
        )
        with patch.object(pd.DataFrame, "sample", side_effect=RuntimeError("no")):
            self.assertEqual(self._capture_plot_size(df, "line"), 10001)

    def test_grouped_sampling_failure_falls_back(self):
        df = pd.DataFrame(
            {
                "name": ["a", "b"] * 5001,
                "samples": list(range(10002)),
                "cycles": range(10002),
            }
        )
        with patch.object(pd.DataFrame, "sample", side_effect=RuntimeError("no")):
            self.assertEqual(self._capture_plot_size(df, "line"), 10002)

    def test_duration_axis_label_variants(self):
        self.assertIsNone(pl._duration_axis_label(pd.DataFrame({"cycles": [1]})))
        per_op = pd.DataFrame({"duration_time/operations": [1.0]})
        self.assertEqual(
            pl._duration_axis_label(per_op), "duration_time[ns]/operations"
        )
        units = pd.DataFrame({"duration_time": [1.0, 2.0], "operations": [1, 1]})
        self.assertEqual(pl._duration_axis_label(units), "duration_time[ns]")
        threaded = pd.DataFrame({"duration_time": [1.0, 2.0], "threads": [1, 2]})
        self.assertEqual(pl._duration_axis_label(threaded), "duration_time[ns]/threads")
        single_thread = pd.DataFrame({"duration_time": [1.0, 2.0], "threads": [1, 1]})
        self.assertEqual(pl._duration_axis_label(single_thread), "duration_time[ns]")

    def test_duration_ns_values_handles_operations_and_threads(self):
        df = pd.DataFrame(
            {
                "duration_time": [8.0, 9.0, 10.0],
                "operations": [2.0, 0.0, None],
                "threads": [2.0, 3.0, 0.0],
            }
        )
        vals = pl._duration_ns_values(df)
        self.assertTrue(pd.isna(vals.iloc[1]))
        self.assertTrue(pd.isna(vals.iloc[2]))
        self.assertEqual(vals.iloc[0], 2.0)
        self.assertIsNone(pl._duration_ns_values(pd.DataFrame({"x": [1]})))

    def test_duration_per_op_values_without_threads_or_denominator(self):
        self.assertTrue(pl._duration_per_op_ns_values(pd.DataFrame({"x": [1]})).empty)
        plain = pd.DataFrame({"duration_time/operations": [4.0, 6.0]})
        self.assertEqual(pl._duration_per_op_ns_values(plain).tolist(), [4.0, 6.0])
        threaded = pd.DataFrame(
            {"duration_time/operations": [4.0, 6.0], "threads": [2.0, 0.0]}
        )
        vals = pl._duration_per_op_ns_values(threaded)
        self.assertEqual(vals.iloc[0], 2.0)
        self.assertTrue(pd.isna(vals.iloc[1]))
        missing = pd.DataFrame(
            {"duration_time/operations": [4.0], "threads": [float("nan")]}
        )
        self.assertEqual(pl._duration_per_op_ns_values(missing).tolist(), [4.0])

    def test_apply_duration_label_updates_matching_axes(self):

        fig, ax = plt.subplots()
        ax.set_xlabel("duration_time")
        ax.set_ylabel("duration_time/operations")
        pl._apply_duration_label(ax, ["duration_time"], "duration_time[ns]")
        self.assertEqual(ax.get_xlabel(), "duration_time[ns]")
        self.assertEqual(ax.get_ylabel(), "duration_time[ns]")
        ax.set_xlabel("cycles")
        pl._apply_duration_label(ax, ["cycles"], "duration_time[ns]")
        self.assertEqual(ax.get_xlabel(), "cycles")
        pl._apply_duration_label(ax, ["duration_time"], "")
        plt.close(fig)

    def test_apply_duration_label_swallows_errors(self):
        ax = Mock()
        ax.get_xlabel.side_effect = RuntimeError("boom")
        ax.get_ylabel.side_effect = RuntimeError("boom")
        pl._apply_duration_label(ax, ["duration_time"], "duration_time[ns]")

    def test_bar_mean_dots_skips_bad_patches(self):
        ax = Mock()
        zero = Mock()
        zero.get_width.return_value = 0
        zero.get_height.return_value = 1
        broken = Mock()
        broken.get_width.side_effect = RuntimeError("boom")
        good = Mock()
        good.get_width.return_value = 1.0
        good.get_height.return_value = 2.0
        good.get_x.return_value = 0.0
        ax.patches = [zero, broken, good]
        pl._bar_mean_dots(ax)
        ax.scatter.assert_called_once()
        self.assertEqual(ax.scatter.call_args.args[1], [2.0])


class TestPlotLayoutHelpers(_PlotTestBase):
    def test_visible_order_and_extra_event(self):
        df = self._df()
        self.assertIsNone(pl._visible_order(df, None, ["a"], "cycles"))
        self.assertIsNone(pl._visible_order(df, "name", None, "cycles"))
        self.assertEqual(pl._visible_order(df, "name", ["a"], "missing"), [])
        self.assertEqual(
            pl._visible_order(df, "name", ["b", "a"], "cycles"), ["b", "a"]
        )
        extra = pl._extra_for_event(
            df, "name", ["a", "b"], {"a": "red", "b": "blue", "c": "green"}, "cycles"
        )
        self.assertEqual(extra["hue_order"], ["a", "b"])
        self.assertEqual(extra["palette"], {"a": "red", "b": "blue"})
        self.assertEqual(pl._extra_for_event(df, None, None, None, "cycles"), {})

    def test_extra_for_event_filters_the_palette_in_one_pass(self):
        class Counted(list):
            calls = 0

            def __iter__(self):
                type(self).calls += 1
                return super().__iter__()

        hue_order = Counted(f"g{i}" for i in range(50))
        palette = {key: i for i, key in enumerate(hue_order)}
        with patch.object(pl, "_visible_order", return_value=hue_order):
            extra = pl._extra_for_event(
                self._df(), "name", hue_order, palette, "cycles"
            )
        self.assertEqual(extra["palette"], palette)
        self.assertLessEqual(Counted.calls, 2)

    def test_shared_palette_sizes_and_missing_labels(self):
        df = pd.DataFrame({"name": [f"n{i}" for i in range(11)]})
        hue_order, palette = pl._shared_palette(df, "name")
        self.assertEqual(len(hue_order), 11)
        self.assertEqual(set(palette), set(hue_order))
        self.assertEqual(pl._shared_palette(df, "missing"), (None, None))
        self.assertEqual(pl._shared_palette(df.iloc[:0], "name"), (None, None))

    def test_numeric_column_and_hue_defaults(self):
        df = self._df()
        self.assertIsNone(pl._numeric_column(df, "missing"))
        self.assertEqual(
            pl._numeric_column(pd.DataFrame({"x": ["1", "bad"]}), "x").tolist()[0],
            1.0,
        )
        self.assertEqual(pl._default_group(df, "name"), "name")
        self.assertEqual(pl._default_group(df, pl._UNSET), "name")
        no_name = pd.DataFrame({"cycles": [1]})
        self.assertIsNone(pl._default_group(no_name, pl._UNSET))
        self.assertEqual(pl._hue_kw(None, None, None, a=1), {"a": 1})
        self.assertEqual(
            pl._hue_kw("name", {"a": 1}, ["a"], a=1),
            {"a": 1, "hue": "name", "palette": {"a": 1}, "hue_order": ["a"]},
        )

    def test_plot_primitives_call_through(self):
        calls = []

        def fn(**kw):
            calls.append(kw)
            return kw

        self.assertIn("data", pl._dist([], "x", fn, group=None))
        self.assertEqual(calls[-1]["x"], "x")
        self.assertIn("y", pl._cat([], "x", fn, group=None))
        self.assertEqual(calls[-1]["y"], "x")
        df = self._df()
        pl._xy(df, "cycles", fn, group=None)
        self.assertIn("x", calls[-1])

    def test_move_legend_below_wraps_for_narrow_figures(self):

        fig, _ = plt.subplots(figsize=(4, 3))
        try:
            handles = [plt.Line2D([], [], label=f"h{i}") for i in range(10)]
            labels = [f"long label number {i}" for i in range(10)]
            leg = pl._move_legend_below(fig, handles, labels)
            self.assertIsNotNone(leg)
            self.assertEqual(len(leg.get_texts()), 10)
        finally:
            plt.close(fig)
        fig, _ = plt.subplots()
        try:
            leg = pl._move_legend_below(fig, [plt.Line2D([], [])], ["x" * 60])
            self.assertEqual(len(leg.get_texts()), 1)
        finally:
            plt.close(fig)

    def test_single_legend_collects_and_dedupes(self):

        fig, ax = plt.subplots()
        ax.plot([0, 1], [0, 1], label="a")
        ax.plot([0, 1], [1, 0], label="b")
        ax.legend()
        try:
            self.assertEqual(pl._single_legend(fig, [ax], ["b", "a"]), 2)
            self.assertEqual(len(fig.legends), 1)
            self.assertEqual(
                [t.get_text() for t in fig.legends[0].get_texts()], ["b", "a"]
            )
        finally:
            plt.close(fig)
        fig, ax = plt.subplots()
        try:
            self.assertEqual(pl._single_legend(fig, [ax]), 0)
        finally:
            plt.close(fig)

    def test_single_legend_reports_omitted_placement(self):

        fig, ax = plt.subplots()
        ax.plot([0, 1], [0, 1], label="a")
        try:
            with patch.object(pl, "_move_legend_below", return_value=None) as below:
                self.assertEqual(pl._single_legend(fig, [ax]), 0)
                below.assert_called_once()
        finally:
            plt.close(fig)

    def test_style_axes(self):

        fig, ax = plt.subplots()
        try:
            pl._style_axes(ax)
            self.assertFalse(ax.spines["top"].get_visible())
            self.assertFalse(ax.spines["right"].get_visible())
            self.assertTrue(ax.get_axisbelow())
        finally:
            plt.close(fig)

    def test_plot_paths_for_directory_output(self):
        paths = pl._resolve_plot_paths("/tmp/plots", [["line"], ["scatter"]])
        self.assertEqual(
            [str(p) for p in paths],
            [
                "/tmp/plots/line.png",
                "/tmp/plots/scatter.png",
            ],
        )
        paths = pl._resolve_plot_paths("o.svg", [["line,scatter"]])
        self.assertEqual([str(p) for p in paths], ["o.svg"])

    def test_save_and_show_or_save(self):

        with tempfile.TemporaryDirectory() as tmp:
            fig, _ = plt.subplots()
            path = pl._save_fig(fig, Path(tmp) / "nested" / "out.png")
            self.assertTrue(Path(path).exists())
            fig, _ = plt.subplots()
            with patch("perf.plot._plt.show"):
                self.assertIsNone(pl._show_or_save(fig, None))
            fig, _ = plt.subplots()
            saved = pl._show_or_save(fig, Path(tmp) / "saved.png")
            self.assertTrue(Path(saved).exists())


class TestPlotBackendAndAscii(unittest.TestCase):
    def setUp(self):

        pl._ensure_backend("Agg")
        self.addCleanup(plt.close, "all")

    def test_backend_name_aliases_and_gui(self):
        import matplotlib

        self.assertEqual(
            pl._backend_name(matplotlib, "sixel"),
            "module://matplotlib-backend-sixel",
        )
        self.assertEqual(pl._backend_name(matplotlib, "ascii"), "module://mpl_ascii")
        self.assertEqual(pl._backend_name(matplotlib, "Agg"), "Agg")
        gui = pl._backend_name(matplotlib, "window")
        self.assertTrue(gui)

    def test_sixel_backend_uses_the_installed_module_name(self):
        for module in pl._SIXEL_MODULES:
            with self.subTest(module=module):
                with patch.object(
                    pl,
                    "_module_available",
                    side_effect=lambda name, module=module: name == module,
                ):
                    self.assertEqual(pl._sixel_backend_name(), f"module://{module}")
        with patch.object(pl, "_module_available", return_value=False):
            self.assertIsNone(pl._sixel_backend_name())

    def test_flow_dot_source_does_not_need_pygraphviz(self):
        import subprocess

        code = (
            "import sys, perf.plot as pl; pl._flow_dot_source(pl._empty_flow());"
            " assert 'pygraphviz' not in sys.modules"
        )
        proc = subprocess.run(
            [sys.executable, "-c", code],
            capture_output=True,
            text=True,
            cwd=str(Path(__file__).resolve().parent.parent),
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_stdout_isatty_and_module_available_guards(self):
        noisy = Mock()
        noisy.isatty.side_effect = RuntimeError("boom")
        with patch("sys.stdout", noisy):
            self.assertFalse(pl._stdout_isatty())
        self.assertFalse(pl._module_available("definitely_missing_module_xyz"))

    def test_da1_parser_variants(self):
        self.assertTrue(pl._da1_supports_sixel(b"\x1b[?4c"))
        self.assertTrue(pl._da1_supports_sixel(b"\x1b[?62;4;6c"))
        self.assertFalse(pl._da1_supports_sixel(b"\x1b[?62;6c"))
        self.assertFalse(pl._da1_supports_sixel(None))

    def _fake_termios(self):
        attrs = [0, 0, 0, 0, 0, 0, [0] * 7]
        return attrs

    def test_query_sixel_support_parses_reply(self):
        attrs = self._fake_termios()
        with (
            patch("os.open", return_value=99),
            patch("termios.tcgetattr", return_value=attrs),
            patch("termios.tcsetattr") as setattr,
            patch("os.write"),
            patch("select.select", return_value=([99], [], [])),
            patch("os.read", return_value=b"\x1b[?62;4;6c"),
            patch("os.close") as close,
        ):
            self.assertTrue(pl._query_sixel_support(timeout=1.0))
        self.assertGreaterEqual(setattr.call_count, 2)
        close.assert_called_once_with(99)

    def test_query_sixel_support_without_reply(self):
        attrs = self._fake_termios()
        with (
            patch("os.open", return_value=99),
            patch("termios.tcgetattr", return_value=attrs),
            patch("termios.tcsetattr"),
            patch("os.write"),
            patch("select.select", return_value=([], [], [])),
            patch("os.read", return_value=b""),
            patch("os.close"),
        ):
            self.assertFalse(pl._query_sixel_support(timeout=0.01))

    def test_query_sixel_support_open_and_write_failures(self):
        with patch("os.open", side_effect=OSError("no tty")):
            self.assertFalse(pl._query_sixel_support())
        attrs = self._fake_termios()
        with (
            patch("os.open", return_value=99),
            patch("termios.tcgetattr", return_value=attrs),
            patch("termios.tcsetattr"),
            patch("os.write", side_effect=OSError("boom")),
            patch("os.close"),
        ):
            self.assertFalse(pl._query_sixel_support())

    def test_terminal_identity_and_capabilities(self):

        pl._terminal_capabilities.cache_clear()
        self.addCleanup(pl._terminal_capabilities.cache_clear)
        env = {"TERM": "xterm", "TERM_PROGRAM": "tmux", "LC_TERMINAL": "iTerm"}
        with (
            patch.dict(os.environ, env, clear=True),
            patch.object(pl, "_stdout_isatty", return_value=False),
        ):
            self.assertEqual(pl._terminal_identity(), ("xterm", "tmux", "iterm", False))
            caps = pl._terminal_capabilities(*pl._terminal_identity())
        self.assertEqual(caps, {"sixel": False, "ascii": True})

    def test_auto_backend_respects_env_and_inline(self):
        import matplotlib

        with patch.dict("os.environ", {"MPLBACKEND": "Agg"}, clear=True):
            with patch.object(matplotlib, "get_backend", return_value="Agg"):
                self.assertEqual(pl._auto_backend(matplotlib), "Agg")
        inline = "module://matplotlib_inline.backend_inline"
        with (
            patch.dict("os.environ", {}, clear=True),
            patch.object(matplotlib, "get_backend", return_value=inline),
        ):
            self.assertEqual(pl._auto_backend(matplotlib), inline)

    def test_auto_backend_enables_inline_in_notebook(self):
        import matplotlib

        shell = Mock()
        with (
            patch.dict("os.environ", {"MPLBACKEND": "Agg"}, clear=True),
            patch.object(pl, "_notebook_shell", return_value=shell),
            patch.object(matplotlib, "get_backend", side_effect=["Agg", "inline"]),
        ):
            self.assertEqual(pl._auto_backend(matplotlib), "inline")
        shell.enable_matplotlib.assert_called_once_with("inline")

    def test_auto_backend_preserves_notebook_widget_backend(self):
        import matplotlib

        shell = Mock()
        widget = "module://ipympl.backend_nbagg"
        with (
            patch.dict("os.environ", {}, clear=True),
            patch.object(pl, "_notebook_shell", return_value=shell),
            patch.object(matplotlib, "get_backend", return_value=widget),
        ):
            self.assertEqual(pl._auto_backend(matplotlib), widget)
        shell.enable_matplotlib.assert_not_called()

    def test_auto_backend_candidate_fallbacks(self):
        import matplotlib

        with (
            patch.dict("os.environ", {}, clear=True),
            patch.object(pl, "_terminal_supports_sixel", return_value=True),
            patch.object(pl, "_terminal_supports_ascii", return_value=True),
            patch.object(pl, "_module_available", return_value=True),
            patch.object(pl.shutil, "which", return_value="/usr/bin/convert"),
            patch.object(matplotlib, "get_backend", return_value="Agg"),
            patch.object(
                matplotlib, "use", side_effect=[RuntimeError("sixel"), None]
            ) as use,
        ):
            self.assertEqual(pl._auto_backend(matplotlib), "Agg")
        self.assertEqual(use.call_count, 2)
        with (
            patch.dict("os.environ", {}, clear=True),
            patch.object(matplotlib, "get_backend", return_value="Agg"),
            patch.object(matplotlib, "use", side_effect=RuntimeError("boom")),
        ):
            self.assertEqual(pl._auto_backend(matplotlib), "Agg")

    def test_ensure_backend_uses_the_imported_matplotlib(self):
        import builtins

        real_import = builtins.__import__

        def fake_import(name, *args, **kwargs):
            if name == "matplotlib":
                raise ImportError("no matplotlib")
            return real_import(name, *args, **kwargs)

        with patch("builtins.__import__", side_effect=fake_import):
            self.assertEqual(pl._ensure_backend("Agg"), "Agg")

    def test_ascii_prepare_filters_invalid_artists(self):
        import numpy as np

        fig, ax = plt.subplots()
        try:
            nan_line = ax.plot([0, np.nan], [0, 1])[0]
            broken_line = ax.plot([0, 1], [0, 1])[0]
            inf_line = ax.plot([0, np.inf], [1, 2])[0]
            scatter = ax.scatter([0, np.inf], [0, 1])
            good = LineCollection([[(0, 0), (1, 1), (2, 2)]])
            bad = LineCollection([[(np.inf, 0), (1, 1)]])
            ax.add_collection(good)
            ax.add_collection(bad)
            keep = plt.Rectangle((0, 0), 1, 1)
            drop = plt.Rectangle((0, 0), 1, 1)
            ax.add_patch(keep)
            ax.add_patch(drop)
            drop.set_width(np.inf)
            ax.legend([inf_line], ["a"])
            with patch.object(
                broken_line, "get_xdata", side_effect=RuntimeError("boom")
            ):
                with patch.object(ax, "get_xlim", side_effect=RuntimeError("boom")):
                    pl._ascii_prepare(fig)
            self.assertNotIn(nan_line, ax.lines)
            self.assertIn(broken_line, ax.lines)
            self.assertTrue(np.isfinite(inf_line.get_xdata()).all())
            self.assertTrue(np.isfinite(inf_line.get_ydata()).all())
            offsets = np.asarray(scatter.get_offsets(), dtype=float)
            self.assertTrue(np.isfinite(offsets).all())
            self.assertEqual(len(offsets), 1)
            self.assertIn(good, ax.collections)
            self.assertNotIn(bad, ax.collections)
            self.assertEqual(len(good.get_segments()), 2)
            self.assertIn(keep, ax.patches)
            self.assertNotIn(drop, ax.patches)
            self.assertIsNone(ax.get_legend())
        finally:
            plt.close(fig)

    def test_ascii_prepare_handles_empty_collections_and_bad_patches(self):
        import numpy as np

        fig, ax = plt.subplots()
        try:
            everywhere_bad = LineCollection([[(np.inf, 0), (np.nan, 1)]])
            ax.add_collection(everywhere_bad)
            scatter = ax.scatter([np.inf, np.nan], [np.nan, np.inf])
            broken = plt.Rectangle((0, 0), 1, 1)
            ax.add_patch(broken)
            with patch.object(broken, "get_x", side_effect=RuntimeError("boom")):
                with patch.object(
                    everywhere_bad, "get_segments", side_effect=RuntimeError("boom")
                ):
                    pl._ascii_prepare(fig)
            self.assertNotIn(everywhere_bad, ax.collections)
            self.assertNotIn(scatter, ax.collections)
            self.assertIn(broken, ax.patches)
        finally:
            plt.close(fig)


class _Bad:
    def __init__(self, exc=RuntimeError):
        self.exc = exc

    def __get__(self, obj, _owner=None):
        raise self.exc


class _BadStr:
    def __str__(self):
        raise RuntimeError


def _obj(**attrs):
    return type("_Fake", (), attrs)()


def _raise(exc=RuntimeError):
    raise exc


def _fake_axes():
    ax = Mock()
    ax.get_legend.return_value = None
    ax.get_xlim.return_value = (0.0, 1.0)
    ax.get_ylim.return_value = (0.0, 1.0)
    ax.lines = []
    ax.collections = []
    ax.patches = []
    return ax


class TestEnsureGroupPaths(unittest.TestCase):
    def test_single_key_group_series_failure(self):
        df = pd.DataFrame({"name": ["a", "b"], "cycles": [1, 2]})
        with patch.object(pl._data, "_group_series", side_effect=RuntimeError):
            out, label = pl.ensure_group(df, ["name"])
        self.assertEqual(label, "name")
        self.assertEqual(list(out["name"]), ["a", "b"])

    def test_group_count_overflow_falls_back(self):
        df = pd.DataFrame(
            {
                "a": ["x"] * 50 + ["y"] * 50,
                "b": ["p"] * 50 + ["q"] * 50,
            }
        )
        with patch.object(pd.Series, "nunique", return_value=200000):
            out, label = pl.ensure_group(df, ["a", "b"])
        self.assertEqual(out[label].iloc[0], "x/p")

    def test_text_failure_in_ordered_path(self):
        df = pd.DataFrame(
            {
                "a": ["x"] * 50 + ["y"] * 50,
                "b": ["p"] * 50 + ["q"] * 50,
            }
        )
        with patch.object(pl, "_text", side_effect=RuntimeError):
            out, label = pl.ensure_group(df, ["a", "b"])
        self.assertEqual(list(out[label]), [""] * len(df))

    def test_ordered_groupby_failure_uses_concat(self):
        df = pd.DataFrame(
            {
                "a": ["x"] * 50 + ["y"] * 50,
                "b": ["p"] * 50 + ["q"] * 50,
            }
        )
        with patch.object(pd.DataFrame, "groupby", side_effect=RuntimeError):
            out, label = pl.ensure_group(df, ["a", "b"])
        self.assertEqual(out[label].iloc[0], "x/p")

    def test_repeated_separators_and_blank_labels(self):
        df = pd.DataFrame({"a": ["a/", ""], "b": ["/b", ""]})
        out, label = pl.ensure_group(df, ["a", "b"])
        self.assertEqual(list(out[label]), ["a/b", ""])

    def test_all_grouping_strategies_fail(self):
        df = pd.DataFrame({"a": ["a/", "b"], "b": ["/b", "/c"]})
        real = _data._group_series
        calls = {"n": 0}

        def _group_series(series):
            calls["n"] += 1
            if calls["n"] == 1:
                raise RuntimeError
            return real(series)

        with (
            patch.object(pl._data, "_group_series", side_effect=_group_series),
            patch.object(pd.Series, "to_numpy", side_effect=RuntimeError),
            patch.object(pd.DataFrame, "agg", side_effect=RuntimeError),
        ):
            out, label = pl.ensure_group(df, ["a", "b"])
        self.assertEqual(list(out[label]), ["", ""])


class TestPlotPaths(unittest.TestCase):
    def setUp(self):
        pl._ensure_backend("Agg")

    def tearDown(self):
        plt.close("all")

    def _df(self, n=8):
        return pd.DataFrame(
            {
                "name": ["a"] * (n // 2) + ["b"] * (n // 2),
                "samples": list(range(n)),
                "cycles": [10 + i for i in range(n)],
                "instructions": [20 + i for i in range(n)],
            }
        )

    def test_three_events_line_charts_hide_extra_axes(self):
        with patch.object(pl._plt, "show") as show:
            pl.plot(
                self._df(),
                ["line"],
                ["cycles", "instructions", "samples"],
                xaxis="samples",
            )
        fig = pl._plt.gcf()
        visible = [ax for ax in fig.axes if ax.get_visible()]
        self.assertEqual(len(visible), 3)
        self.assertEqual(sum(1 for ax in fig.axes if not ax.get_visible()), 0)
        show.assert_called_once()

    def test_line_errorbar_and_materialized_expression(self):
        df = self._df()
        with patch.object(pl._plt, "show"):
            pl.plot(df, ["line"], ["cycles"], xaxis="cycles / 2")
        fig = pl._plt.gcf()
        self.assertEqual(fig.axes[0].get_xlabel(), "cycles / 2")
        self.assertTrue(fig.axes[0].get_lines())

    def test_axis_materialization_failures(self):
        df = self._df()
        with (
            patch.object(pl, "_materialize_axis", side_effect=RuntimeError),
            patch.object(pl._plt, "show"),
        ):
            pl.plot(df, ["line"], ["cycles"], xaxis="samples", yaxis="cycles")

    def test_duration_conversion_failure(self):
        df = self._df()
        df["duration_time"] = [float(i) for i in range(len(df))]
        with (
            patch.object(pl, "_duration_ns_values", side_effect=RuntimeError),
            patch.object(pl._plt, "show"),
        ):
            pl.plot(df, ["line"], ["duration_time"])

    def test_event_fallback_import_failure(self):
        df = pd.DataFrame({"name": ["a"], "cycles": [1]})
        with (
            patch("perf.data.metric_columns", side_effect=RuntimeError),
            patch.object(pl._plt, "show"),
        ):
            pl.plot(df, ["line"])
        self.assertEqual(plt.gcf().axes[0].get_ylabel(), "cycles")

    @patch.object(pl, "_CHART", new_callable=dict)
    def test_cap_samples_after_per_group_quota(self, charts):
        charts.update(pl._CHART)
        charts["swarm"] = lambda *args, **kwargs: None
        df = pd.DataFrame(
            {"name": [f"g{i}" for i in range(1501)], "cycles": range(1501)}
        )
        with (
            patch.object(pl, "_single_legend", return_value=0),
            patch.object(pl, "_shared_palette", return_value=(None, None)),
            patch.object(pl._plt, "show"),
        ):
            pl.plot(df, ["swarm"], ["cycles"])

    @patch.object(pl, "_CHART", new_callable=dict)
    def test_cap_group_count_failure_samples_all(self, charts):
        charts.update(pl._CHART)
        charts["line"] = lambda *args, **kwargs: None
        df = pd.DataFrame({"name": ["g"] * 10001, "cycles": range(10001)})
        with (
            patch.object(pd.Series, "nunique", side_effect=RuntimeError),
            patch.object(pl, "_single_legend", return_value=0),
            patch.object(pl, "_shared_palette", return_value=(None, None)),
            patch.object(pl._plt, "show"),
        ):
            pl.plot(df, ["line"], ["cycles"])


class TestSeriesAndColumnPaths(unittest.TestCase):
    def _df(self):
        return pd.DataFrame({"name": ["a", "b"], "cycles": [1, 2]})

    def test_resolve_x_none_and_non_string(self):
        df = self._df()
        self.assertIsNone(pl._resolve_x_series(df, None))
        with self.assertRaises(KeyError):
            pl._resolve_x_series(df, 5)

    def test_resolve_x_rename_failure(self):
        from perf.arch import x86_64

        df = pd.DataFrame({"data.rdi": [1, 2]})
        with (
            patch.object(pl, "get_arch", return_value=x86_64),
            patch.object(pd.Series, "rename", side_effect=RuntimeError),
        ):
            out = pl._resolve_x_series(df, "data.arg0")
        self.assertEqual(list(out), [1, 2])

    def test_resolve_x_scans_canonical_columns_rename_failure(self):
        from perf.arch import x86_64

        df = pd.DataFrame({"data.arg0": [1, 2]})
        with (
            patch.object(pl, "get_arch", return_value=x86_64),
            patch.object(pd.Series, "rename", side_effect=RuntimeError),
        ):
            out = pl._resolve_x_series(df, "data.rdi")
        self.assertEqual(list(out), [1, 2])

    def test_resolve_x_column_comparison_failure(self):
        df = pd.DataFrame({"bad": [1, 2]})
        with patch.object(pl, "_canonical_data_col", side_effect=RuntimeError):
            with self.assertRaises(KeyError):
                pl._resolve_x_series(df, "data.rdi")

    def test_resolve_x_alias_paths(self):
        series = pd.Series([3, 4])
        empty = pd.DataFrame(index=[0, 1])
        with patch.object(pl, "_alias_data_columns", return_value={"data.foo": series}):
            self.assertEqual(list(pl._resolve_x_series(empty, "data.foo")), [3, 4])
        with (
            patch.object(pl, "_canonical_data_col", return_value="data.rdi"),
            patch.object(pl, "_alias_data_columns", return_value={"data.rdi": series}),
        ):
            self.assertEqual(list(pl._resolve_x_series(empty, "data.rdi")), [3, 4])

    def test_resolve_x_data_attrs(self):
        df = self._df()
        df.attrs["data"] = {"reg": {"rax": 7}}
        self.assertEqual(list(pl._resolve_x_series(df, "data.rax")), [7, 7])
        with patch("perf.bench.data_param_columns", return_value={}):
            self.assertEqual(list(pl._resolve_x_series(df, "data.rax")), [7, 7])

    def test_resolve_x_data_column_failure(self):
        df = self._df()
        df.attrs["data"] = {"reg": {"rax": 7}}
        with patch("perf.bench.data_param_columns", side_effect=RuntimeError):
            self.assertEqual(list(pl._resolve_x_series(df, "data.rax")), [7, 7])

    def test_resolve_x_config_column_failure(self):
        df = self._df()
        df.attrs["config"] = {"alpha": 1}
        with patch("perf.bench.config_param_columns", side_effect=RuntimeError):
            with self.assertRaises(KeyError):
                pl._resolve_x_series(df, "config.missing")

    def test_resolve_x_eval_series_failure(self):
        real = pd.Series

        def series(*args, **kwargs):
            if kwargs.get("name") == "1 + 1":
                raise RuntimeError
            return real(*args, **kwargs)

        with patch.object(pl.pd, "Series", side_effect=series):
            self.assertEqual(pl._resolve_x_series(self._df(), "1 + 1"), 2)

    def test_xaxis_materialize_none(self):
        df = self._df()
        with patch.object(pl, "_resolve_x_series", return_value=None):
            self.assertIsInstance(pl._xaxis(df, "cycles"), range)
        with patch.object(pl, "_resolve_x_series", return_value=None):
            self.assertIs(pl._materialize_axis(df, "cycles"), df)

    def test_resolve_group_keys_dedupes(self):
        df = pd.DataFrame({"a": ["x"], "b": ["y"]})
        _, keys = pl._resolve_group_keys(df, ["a", "a", "b"])
        self.assertEqual(keys, ["a", "b"])

    def test_group_series_edge_paths(self):
        class BadSeries(pd.Series):
            def isna(self):
                raise RuntimeError

        out = _data._group_series(BadSeries(["a", "nan", ""]))
        self.assertEqual(list(out), ["a", "", ""])

        with patch.object(pl.pd, "unique", side_effect=RuntimeError):
            out = _data._group_series(pd.Series(["a", "none"]))
        self.assertEqual(list(out), ["a", ""])

        with patch.object(pl.pd, "unique", return_value=[_BadStr()]):
            out = _data._group_series(pd.Series(["a"]))
        self.assertEqual(list(out), ["a"])

        class NoAstype:
            def isna(self):
                return pd.Series([False])

            def astype(self, _dtype):
                raise RuntimeError

        bad = NoAstype()
        self.assertIs(_data._group_series(bad), bad)

    def test_alias_data_columns_failures(self):
        class Frame:
            def __init__(self, frame):
                self._frame = frame
                self.columns = list(frame.columns)

            def __getitem__(self, key):
                return self._frame[key]

        df = Frame(pd.DataFrame({"data.rdi": [1, 2]}))
        from perf.arch import x86_64

        with (
            patch.object(pl, "get_arch", return_value=x86_64),
            patch.object(x86_64, "data_reg_keys", side_effect=RuntimeError),
        ):
            aliases = pl._alias_data_columns(df)
        self.assertIn("data.arg0", aliases)
        with (
            patch.object(pl, "get_arch", return_value=x86_64),
            patch.object(x86_64, "arg_alias", side_effect=RuntimeError),
        ):
            aliases = pl._alias_data_columns(df)
        self.assertEqual(set(aliases), {"rdi"})


class TestCatAndDurations(unittest.TestCase):
    def tearDown(self):
        plt.close("all")

    def test_cat_legend_label_failures(self):
        df = pd.DataFrame({"name": ["a", "b"], "cycles": [1, 2]})
        _fig, ax = plt.subplots()
        ax.plot([0, 1], [0, 1], label="a")
        methods = [
            "get_legend_handles_labels",
            "set_xlabel",
            "tick_params",
            "set_xticks",
        ]
        for name in methods:
            with self.subTest(method=name):
                with patch.object(plt.Axes, name, side_effect=RuntimeError):
                    pl._cat(df, "cycles", Mock(return_value=None), group="name")
        with patch.object(pl._plt, "gca", side_effect=RuntimeError):
            pl._cat(df, "cycles", Mock(return_value=None), group="name")

    def test_cat_without_legend_leaves_labels(self):
        df = pd.DataFrame({"name": ["a", "b"], "cycles": [1, 2]})
        plt.subplots()
        with patch.object(plt.Axes, "get_legend_handles_labels", return_value=([], [])):
            pl._cat(df, "cycles", Mock(return_value=None), group="name")
        self.assertEqual(plt.gca().get_xlabel(), "")

    def test_visible_order_failure(self):
        df = Mock()
        df.columns = ["name", "cycles"]
        self.assertEqual(
            pl._visible_order(df, "name", ["a", "b"], "cycles"), ["a", "b"]
        )

    def test_extra_for_event_empty_and_palette_failure(self):
        df = pd.DataFrame({"name": ["a"], "cycles": [float("nan")]})
        extra = pl._extra_for_event(df, "name", ["a"], {"a": "red"}, "cycles")
        self.assertEqual(extra["hue_order"], ["a"])

        class BadPalette(dict):
            def items(self):
                raise RuntimeError

        df = pd.DataFrame({"name": ["a"], "cycles": [1]})
        extra = pl._extra_for_event(df, "name", ["a"], BadPalette(a="red"), "cycles")
        self.assertIsInstance(extra["palette"], BadPalette)

    def test_numeric_and_duration_column_failures(self):
        bad = _obj(columns=_Bad())
        self.assertIsNone(pl._numeric_column(bad, "x"))
        self.assertIsNone(pl._duration_axis_label(bad))

        df = pd.DataFrame(
            {
                "duration_time": [1.0, 2.0],
                "threads": [1, 2],
                "operations": [1.0, 1.0],
            }
        )
        real = pl._numeric_column

        def threads_fail(frame, name):
            if name == "threads":
                raise RuntimeError
            return real(frame, name)

        with patch.object(pl, "_numeric_column", side_effect=threads_fail):
            self.assertEqual(pl._duration_axis_label(df), "duration_time[ns]")

        def ops_none(frame, name):
            if name == "operations":
                return None
            return real(frame, name)

        with patch.object(pl, "_numeric_column", side_effect=ops_none):
            self.assertEqual(pl._duration_axis_label(df), "duration_time[ns]/threads")

        def ops_fail(frame, name):
            if name == "operations":
                raise RuntimeError
            return real(frame, name)

        with patch.object(pl, "_numeric_column", side_effect=ops_fail):
            self.assertEqual(pl._duration_axis_label(df), "duration_time[ns]/threads")

    def test_duration_value_failures(self):
        df = pd.DataFrame({"duration_time": [1.0, 2.0], "operations": [1, 1]})
        real = pl._numeric_column

        def ops_fail(frame, name):
            if name == "operations":
                raise RuntimeError
            return real(frame, name)

        with patch.object(pl, "_numeric_column", side_effect=ops_fail):
            self.assertEqual(list(pl._duration_ns_values(df)), [1.0, 2.0])

        df = pd.DataFrame({"duration_time": [1.0, 2.0], "threads": [1, 1]})

        def threads_fail(frame, name):
            if name == "threads":
                raise RuntimeError
            return real(frame, name)

        with patch.object(pl, "_numeric_column", side_effect=threads_fail):
            self.assertEqual(list(pl._duration_ns_values(df)), [1.0, 2.0])

        with patch.object(pd.Series, "copy", side_effect=RuntimeError):
            self.assertEqual(list(pl._duration_ns_values(df)), [1.0, 2.0])

        per_op = pd.DataFrame(
            {"duration_time/operations": [1.0, 2.0], "threads": [1, 1]}
        )
        with patch.object(pl, "_numeric_column", side_effect=threads_fail):
            self.assertEqual(list(pl._duration_per_op_ns_values(per_op)), [1.0, 2.0])
        with patch.object(pd.Series, "copy", side_effect=RuntimeError):
            self.assertEqual(list(pl._duration_per_op_ns_values(per_op)), [1.0, 2.0])

    def test_apply_duration_label_edge_paths(self):
        _fig, ax = plt.subplots()
        ax.set_xlabel("other")
        ax.set_ylabel("other")
        pl._apply_duration_label(ax, ["duration_time"], "duration_time[ns]")
        with patch.object(plt.Axes, "set_xlabel", side_effect=RuntimeError):
            pl._apply_duration_label(ax, ["duration_time"], "duration_time[ns]")

        class BadEvents:
            def __iter__(self):
                raise RuntimeError

        pl._apply_duration_label(ax, BadEvents(), "duration_time[ns]")


class TestDrawingHelpers(unittest.TestCase):
    def test_nonnegative_sd_finite_failure(self):
        with patch("numpy.isfinite", side_effect=RuntimeError):
            self.assertEqual(pl._nonnegative_sd([1, 2]), (0.0, 0.0))

    def test_nonnegative_sd_nan_std(self):
        class Array:
            size = 2

            def __getitem__(self, _item):
                return self

            def mean(self):
                return 3.0

            def std(self, **_kwargs):
                return float("nan")

        with (
            patch("numpy.asarray", return_value=Array()),
            patch("numpy.isfinite", return_value=True),
        ):
            self.assertEqual(pl._nonnegative_sd([1, 2]), (3.0, 3.0))

    def test_bar_mean_dot_failures(self):
        class BadPatch:
            def get_width(self):
                raise RuntimeError

        ax = Mock()
        ax.patches = [BadPatch()]
        pl._bar_mean_dots(ax)
        self.assertTrue(ax.scatter.called is False)

        patch_obj = Mock()
        patch_obj.get_width.return_value = 1
        patch_obj.get_height.return_value = 1
        ax = Mock()
        ax.patches = [patch_obj]
        ax.scatter.side_effect = RuntimeError
        pl._bar_mean_dots(ax)

        ax = _obj(patches=_Bad())
        pl._bar_mean_dots(ax)

    def test_style_axes_without_spines_and_despine_failure(self):
        ax = Mock()
        ax.spines = {}
        with patch.object(pl._sns, "despine", side_effect=RuntimeError):
            pl._style_axes(ax)
        self.assertTrue(ax.grid.called)

    def test_ascii_canvas_failure(self):
        self.assertFalse(pl._ascii_canvas(_obj(canvas=_Bad())))

    def test_ascii_legend_import_failure(self):
        with patch.dict(sys.modules, {"mpl_ascii.parsing": None}):
            pl._ascii_legend_frames()

    def test_ascii_legend_frames(self):
        from mpl_ascii.parsing import figure as figure_module

        fig = plt.figure()
        legend = fig.legend([Line2D([], [], label="a")], ["a"])
        legend.set_frame_on(False)
        original = figure_module.parse_artist
        flag = getattr(figure_module, "_perf_legend_frames", False)
        shape = types.SimpleNamespace(points=[0, 1, 2, 3], lines=[0, 1, 2, 3])
        try:
            figure_module._perf_legend_frames = False
            figure_module.parse_artist = lambda artist, order: ([shape], [])
            pl._ascii_legend_frames()
            shapes, _texts = figure_module.parse_artist(legend, 0)
            self.assertEqual(shapes, [])
            with patch.object(type(legend), "get_frame_on", side_effect=RuntimeError):
                shapes, _texts = figure_module.parse_artist(legend, 0)
            self.assertEqual(shapes, [shape])
        finally:
            figure_module.parse_artist = original
            figure_module._perf_legend_frames = flag
            plt.close("all")

    def test_ascii_legend_height_fallbacks(self):
        fig = Mock()
        fig.get_size_inches.side_effect = RuntimeError
        self.assertGreater(pl._ascii_legend_height(fig, ["a"]), 0)
        fig = Mock()
        fig.get_size_inches.return_value = (10, 0)
        self.assertGreater(pl._ascii_legend_height(fig, ["a"]), 0)

    def test_layout_renderer_paths(self):
        fig = Mock()
        fig.canvas.get_renderer.return_value = "renderer"
        fig.canvas.draw.side_effect = RuntimeError
        self.assertEqual(pl._layout_renderer(fig), "renderer")

        fig = Mock()
        fig.canvas.get_renderer.side_effect = RuntimeError
        fig.set_canvas.side_effect = RuntimeError
        with patch(
            "matplotlib.backends.backend_agg.FigureCanvasAgg",
            side_effect=RuntimeError,
        ):
            self.assertIsNone(pl._layout_renderer(fig))

    def test_legend_below_ncol_variants(self):
        fig = Mock()
        fig.get_size_inches.return_value = (10, 5)
        fig.dpi = 100
        self.assertEqual(pl._legend_below_ncol(fig, ["a"]), 1)
        self.assertEqual(pl._legend_below_ncol(fig, ["a" * 50, "b", "c"]), 1)
        self.assertEqual(pl._legend_below_ncol(fig, ["a" * 30, "b", "c", "d"]), 3)
        fig = Mock()
        fig.get_size_inches.side_effect = RuntimeError
        fig.dpi = 100
        self.assertEqual(pl._legend_below_ncol(fig, []), 1)
        self.assertEqual(pl._legend_below_ncol(fig, [_BadStr(), "b"]), 2)

    def test_move_legend_below_removes_old_and_narrows(self):
        fig = Mock()
        fig.get_size_inches.return_value = (10, 5)
        fig.dpi = 100
        fig.axes = []
        old = Mock()
        old.remove.side_effect = RuntimeError
        fig.legends = [old]
        legend = Mock()
        legend.get_window_extent.return_value = types.SimpleNamespace(
            width=5000, height=50, x0=0, x1=5000, y0=0, y1=50
        )
        fig.legend.return_value = legend
        with patch.object(pl, "_legend_below_ncol", return_value=4):
            self.assertIs(pl._move_legend_below(fig, [1], ["a", "b"]), legend)
        self.assertGreaterEqual(legend.remove.call_count, 1)

    def test_move_legend_below_extent_and_size_failures(self):
        fig = Mock()
        fig.get_size_inches.side_effect = RuntimeError
        fig.dpi = 100
        fig.axes = []
        legend = Mock()
        legend.get_window_extent.side_effect = RuntimeError
        fig.legend.return_value = legend
        self.assertIs(pl._move_legend_below(fig, [1], ["a"]), legend)

        fig = Mock()
        fig.get_size_inches.return_value = (10, 5)
        fig.dpi = 100
        fig.axes = []
        legend = Mock()
        legend.get_window_extent.side_effect = RuntimeError
        fig.legend.return_value = legend
        fig.tight_layout.side_effect = RuntimeError
        fig.subplots_adjust.side_effect = RuntimeError
        self.assertIs(pl._move_legend_below(fig, [1], ["a"]), legend)

    def test_move_legend_below_zero_height_and_invisible_axes(self):
        fig = Mock()
        fig.get_size_inches.return_value = (10, 0)
        fig.dpi = 100
        fig.legends = []
        legend = Mock()
        legend.get_window_extent.return_value = types.SimpleNamespace(
            width=10, height=5, x0=0, x1=10, y0=0, y1=5
        )
        fig.legend.return_value = legend
        visible = Mock()
        visible.get_visible.return_value = False
        tight_none = Mock()
        tight_none.get_visible.return_value = True
        tight_none.get_tightbbox.return_value = None
        fig.axes = [visible, tight_none]
        self.assertIs(pl._move_legend_below(fig, [1], ["a"]), legend)

    def test_legend_entries_edge_paths(self):
        invisible = Mock()
        invisible.get_visible.return_value = False
        self.assertEqual(pl._legend_entries([invisible]), {})

        broken = Mock()
        broken.get_visible.return_value = True
        broken.get_legend_handles_labels.side_effect = RuntimeError
        broken.get_legend.side_effect = RuntimeError
        self.assertEqual(pl._legend_entries([broken]), {})

        class BadTextLegend:
            @property
            def legend_handles(self):
                raise RuntimeError

            def get_texts(self):
                raise RuntimeError

        ax = Mock()
        ax.get_visible.return_value = True
        ax.get_legend_handles_labels.return_value = ([], [])
        ax.get_legend.return_value = BadTextLegend()
        self.assertEqual(pl._legend_entries([ax]), {})

        class MismatchLegend:
            legend_handles = ["h"]

            def get_texts(self):
                return ["a", "b"]

        ax = Mock()
        ax.get_visible.return_value = True
        ax.get_legend_handles_labels.return_value = ([], [])
        ax.get_legend.return_value = MismatchLegend()
        self.assertEqual(pl._legend_entries([ax]), {})

    def test_single_legend_get_legend_failure_and_empty_order(self):
        ax = Mock()
        ax.get_legend.side_effect = RuntimeError
        fig = Mock()
        self.assertEqual(pl._single_legend(fig, [ax], entries={}), 0)
        self.assertEqual(
            pl._single_legend(fig, [ax], hue_order=["a"], entries={"a": 1}),
            1,
        )

    def test_save_fig_close_failure(self):
        fig = plt.figure()
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(plt, "close", side_effect=RuntimeError):
                out = pl._save_fig(fig, Path(tmp) / "x.png")
            self.assertTrue(Path(out).exists())


class TestAsciiPrepare(unittest.TestCase):
    def tearDown(self):
        plt.close("all")

    def test_ascii_prepare_legend_removal_failures(self):
        fig, ax = plt.subplots()
        ax.plot([0, 1], [0, 1], label="a")
        ax.legend()
        with patch.object(plt.Axes, "get_legend", side_effect=RuntimeError):
            pl._ascii_prepare(fig)
        fig, ax = plt.subplots()
        ax.plot([0, 1], [0, 1], label="a")
        ax.legend()
        with patch("matplotlib.legend.Legend.remove", side_effect=RuntimeError):
            pl._ascii_prepare(fig)

    def test_ascii_prepare_line_errors(self):
        fig, ax = plt.subplots()
        ax.plot([0, 1], [float("nan"), 1])
        with patch.object(Line2D, "remove", side_effect=RuntimeError):
            pl._ascii_prepare(fig)
        fig, ax = plt.subplots()
        ax.plot([0, 1], [float("inf"), 1])
        with patch.object(Line2D, "set_data", side_effect=RuntimeError):
            pl._ascii_prepare(fig)

    def test_ascii_prepare_line_collections(self):
        fig, ax = plt.subplots()
        coll = LineCollection([[(0, 0), (1, 1)], [(0, 0), (1, 1), (2, 2)]])
        ax.add_collection(coll)
        pl._ascii_prepare(fig)
        self.assertEqual(len(coll.get_segments()), 3)

        fig, ax = plt.subplots()
        coll = LineCollection([[(0, 0), (float("nan"), 1)]])
        ax.add_collection(coll)
        pl._ascii_prepare(fig)
        self.assertNotIn(coll, ax.collections)

        fig, ax = plt.subplots()
        coll = LineCollection([[(0, 0), (1, 1)]])
        ax.add_collection(coll)
        with patch.object(LineCollection, "set_segments", side_effect=RuntimeError):
            pl._ascii_prepare(fig)

    def test_ascii_prepare_collection_removal_failure(self):
        fig, ax = plt.subplots()
        coll = LineCollection([[(0, 0), (float("nan"), 1)]])
        ax.add_collection(coll)
        with patch.object(LineCollection, "remove", side_effect=RuntimeError):
            pl._ascii_prepare(fig)

    def test_ascii_prepare_offset_collections(self):
        fig, ax = plt.subplots()
        ax.scatter([0, 1], [0, 1])
        pl._ascii_prepare(fig)

        fig, ax = plt.subplots()
        ax.scatter([float("nan"), float("nan")], [0, 1])
        pl._ascii_prepare(fig)

        fake = _fake_axes()
        fake.collections = [_obj(get_offsets=_raise)]
        pl._ascii_prepare(_obj(axes=[fake], legends=[]))

    def test_ascii_prepare_path_collection_facecolor_fallback(self):
        from matplotlib.collections import PathCollection
        from matplotlib.path import Path as MplPath

        fig, ax = plt.subplots()
        try:
            fliers = PathCollection([MplPath.unit_circle()], offsets=[[0, 1], [1, 2]])
            fliers.set_facecolor("none")
            fliers.set_edgecolor("0.45")
            ax.add_collection(fliers)
            blank = PathCollection([MplPath.unit_circle()], offsets=[[0, 0]])
            blank.set_facecolor("none")
            blank.set_edgecolor("none")
            ax.add_collection(blank)
            pl._ascii_prepare(fig)
            self.assertEqual(len(fliers.get_facecolor()), 1)
            self.assertNotIn(blank, ax.collections)
        finally:
            plt.close(fig)

    def test_ascii_prepare_patch_errors(self):
        fake = _fake_axes()
        fake.patches = [
            _obj(
                get_x=_raise,
                get_y=_raise,
                get_width=_raise,
                get_height=_raise,
            )
        ]
        pl._ascii_prepare(_obj(axes=[fake], legends=[]))

        fake = _fake_axes()
        fake.patches = [
            _obj(
                get_x=lambda: 0,
                get_y=lambda: 0,
                get_width=lambda: 0,
                get_height=lambda: 0,
                remove=_raise,
            )
        ]
        pl._ascii_prepare(_obj(axes=[fake], legends=[]))

    def test_ascii_prepare_figure_legend_failure(self):
        pl._ascii_prepare(_obj(axes=[], legends=[_obj(remove=_raise)]))

    def test_ascii_canvas_guard_clips_out_of_bounds(self):
        from mpl_ascii.layout.discrete_point import DiscretePoint
        from mpl_ascii.presentation.glyphs import Glyph
        from mpl_ascii.rendering.canvas import AsciiCanvas

        pl._ascii_canvas_guard()
        pl._ascii_canvas_guard()
        canvas = AsciiCanvas.initialise(2, 3)
        canvas.add(DiscretePoint(1, 0), Glyph("a", None))
        canvas.add(DiscretePoint(3, 0), Glyph("b", None))
        canvas.add(DiscretePoint(0, 2), Glyph("c", None))
        canvas.add(DiscretePoint(-1, 0), Glyph("d", None))
        canvas.add(DiscretePoint(0, -1), Glyph("e", None))
        canvas.add(_obj(get_row_column_coords=_raise), Glyph("f", None))
        self.assertEqual(str(canvas), "   \n a ")

    def test_ascii_canvas_guard_import_failure(self):
        with patch.dict(sys.modules, {"mpl_ascii.rendering.canvas": None}):
            pl._ascii_canvas_guard()


class TestTerminalHelpers(unittest.TestCase):
    def test_available_inches_bad_dpi(self):
        class BadParams:
            def get(self, _name, default=None):
                raise RuntimeError

        with (
            patch.object(pl.sys.stdout, "isatty", return_value=True),
            patch.object(pl._plt, "rcParams", BadParams()),
            patch.object(
                pl.os, "get_terminal_size", return_value=os.terminal_size((80, 24))
            ),
        ):
            size = pl._available_inches(None)
        self.assertIsNotNone(size)

    def test_query_sixel_support_blocking_and_empty_reads(self):
        attrs = [0, 0, 0, 0, 0, 0, [0, 0]]
        with (
            patch.object(pl.os, "open", return_value=9),
            patch("termios.tcgetattr", return_value=attrs),
            patch("termios.tcsetattr"),
            patch.object(pl.os, "write"),
            patch("select.select", return_value=([9], [], [])),
            patch.object(pl.os, "read", side_effect=[BlockingIOError, b""]),
            patch.object(pl.os, "close"),
        ):
            self.assertFalse(pl._query_sixel_support(0.05))

    def test_query_sixel_support_restore_and_close_failures(self):
        with (
            patch.object(pl.os, "open", return_value=9),
            patch("termios.tcgetattr", return_value=[0, 0, 0, 0, 0, 0, [0, 0]]),
            patch("termios.tcsetattr", side_effect=RuntimeError),
            patch.object(pl.os, "close", side_effect=RuntimeError),
        ):
            self.assertFalse(pl._query_sixel_support(0.01))

    def test_query_sixel_support_open_failure(self):
        with patch.object(pl.os, "open", side_effect=OSError):
            self.assertFalse(pl._query_sixel_support(0.01))

    def test_auto_backend_current_failure(self):
        mpl = Mock()
        mpl.get_backend.side_effect = [RuntimeError, "Agg"]
        with (
            patch.dict(os.environ, {}, clear=True),
            patch.object(pl, "_terminal_supports_sixel", return_value=False),
            patch.object(pl, "_terminal_supports_ascii", return_value=False),
        ):
            self.assertEqual(pl._auto_backend(mpl), "Agg")

    def test_auto_backend_all_failures(self):
        mpl = Mock()
        mpl.get_backend.side_effect = RuntimeError
        mpl.use.side_effect = RuntimeError
        with (
            patch.dict(os.environ, {}, clear=True),
            patch.object(pl, "_terminal_supports_sixel", return_value=False),
            patch.object(pl, "_terminal_supports_ascii", return_value=False),
        ):
            self.assertIsNone(pl._auto_backend(mpl))

    def test_da1_supports_sixel(self):
        self.assertTrue(pl._da1_supports_sixel(b"\x1b[?4;1c"))
        self.assertFalse(pl._da1_supports_sixel(b"\x1b[?1;2c"))


class TestPlotPure(unittest.TestCase):
    def test_node_and_edge_kind(self):
        from perf.plot import _edge_kind, _node_kind  # pylint: disable=import-error,no-name-in-module

        self.assertEqual(_node_kind(0x1000, "ret", False, 0x1000), "entry")
        self.assertEqual(_node_kind(0x2000, "ret", False, 0x1000), "return")
        self.assertEqual(_node_kind(0x2000, "hlt", False, 0x1000), "exit")
        self.assertEqual(_node_kind(0x2000, "mov", True, 0x1000), "branch")
        self.assertEqual(_node_kind(0x2000, "mov", False, 0x1000), "block")
        self.assertEqual(_edge_kind("jmp", True), "fallthrough")
        self.assertEqual(_edge_kind("jmp", False), "unconditional")
        self.assertEqual(_edge_kind("je", False), "conditional")
        self.assertEqual(_edge_kind("nop", False), "jump")

    def test_flow_helpers(self):
        from perf.plot import _missing_flow_columns  # pylint: disable=import-error,no-name-in-module

        self.assertEqual(
            _missing_flow_columns(pd.DataFrame({"a": [1]})),
            ["address", "size", "assembly-intel/assembly-att"],
        )
        self.assertEqual(
            _missing_flow_columns(None),
            ["address", "size", "assembly-intel/assembly-att"],
        )
        self.assertEqual(
            _missing_flow_columns(
                pd.DataFrame(
                    {
                        "address": [0x1000],
                        "size": [1],
                        "assembly-intel": ["ret"],
                    }
                )
            ),
            [],
        )

    def test_flow_without_address_is_empty(self):
        from perf.plot import _flow_from_frame, _missing_flow_columns  # pylint: disable=import-error,no-name-in-module

        df = pd.DataFrame(
            {
                "encoding": ["eb 01", "90", "c3"],
                "size": [2, 1, 1],
                "assembly-intel": ["jmp .L3", "nop", "ret"],
            }
        )
        self.assertEqual(_flow_from_frame(df), pl._empty_flow())
        self.assertEqual(_missing_flow_columns(df), ["address"])

    def test_flow_from_encoding_without_size_is_empty(self):
        from perf.plot import _flow_from_frame  # pylint: disable=import-error,no-name-in-module

        df = pd.DataFrame(
            {
                "encoding": ["eb 01", "90", "c3"],
                "assembly-intel": ["jmp .L3", "nop", "ret"],
            }
        )
        self.assertEqual(_flow_from_frame(df), pl._empty_flow())

    def test_flow_from_encoding_keeps_addresses(self):
        from perf.plot import _flow_from_frame  # pylint: disable=import-error,no-name-in-module

        df = pd.DataFrame(
            {
                "address": [0x1000, 0x1002, 0x1003],
                "encoding": ["eb 01", "90", "c3"],
                "size": [2, 1, 1],
                "assembly-intel": ["jmp .L1003", "nop", "ret"],
            }
        )
        graph = _flow_from_frame(df)
        self.assertEqual(
            [node["id"] for node in graph["nodes"]], [0x1000, 0x1002, 0x1003]
        )
        self.assertIn(
            (0x1000, 0x1003, "unconditional"),
            [(edge["source"], edge["target"], edge["kind"]) for edge in graph["edges"]],
        )

    def test_flow_node_text(self):
        from perf.plot import _flow_node_text  # pylint: disable=import-error,no-name-in-module

        self.assertIn("", _flow_node_text({"lines": []})[0])
        self.assertIn("a", _flow_node_text({"address": None, "lines": ["a", "b"]})[0])
        self.assertIn("zz", _flow_node_text({"address": "zz", "lines": ["a", "b"]})[0])

    def test_flow_display_layout_routes_cycles_and_skips_missing_nodes(self):
        nodes = [
            {"id": 0, "address": 0, "lines": ["a"]},
            {"id": 1, "address": 1, "lines": ["b"]},
            {"id": 2, "address": 2, "lines": ["c"]},
            {"id": 3, "address": 3, "lines": ["d"]},
        ]
        graph = {
            "nodes": nodes,
            "edges": [
                {"source": 0, "target": 1, "kind": "jump"},
                {"source": 1, "target": 2, "kind": "jump"},
                {"source": 2, "target": 3, "kind": "jump"},
                {"source": 3, "target": 1, "kind": "jump"},
                {"source": 0, "target": 3, "kind": "jump"},
                {"source": 1, "target": 1, "kind": "jump"},
                {"source": 99, "target": 1, "kind": "jump"},
            ],
        }
        boxes, positions, routed = pl._flow_display_layout(graph)
        self.assertEqual(set(boxes), {"0", "1", "2", "3"})
        self.assertEqual(set(positions), {"0", "1", "2", "3"})
        self.assertEqual(len(routed), 6)
        self.assertTrue(any(len(route) == 4 for route, _kind, _a, _b in routed))

    def test_sample_rows_caps_large_frames(self):
        df = pd.DataFrame({"g": list(range(10)), "v": list(range(10))})
        out = pl._sample_rows(df, ["g"], 3)
        self.assertEqual(len(out), 3)
        with patch.object(pd.DataFrame, "groupby", side_effect=RuntimeError("boom")):
            out = pl._sample_rows(df, ["g"], 3)
        self.assertEqual(len(out), 3)

    def test_auto_types_tolerates_bad_columns(self):
        class BadFrame:
            attrs = {}

            @property
            def columns(self):
                raise RuntimeError("columns")

        self.assertEqual(pl._auto_types(BadFrame()), ["ecdf"])

    def test_ascii_figure_saving_uses_canvas_and_fallback(self):
        from types import SimpleNamespace

        fig = SimpleNamespace()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "a" / "out.txt"

            class Canvas:
                def __init__(self, _fig):
                    pass

                def print_txt(self, target):
                    Path(target).write_text("ascii", encoding="utf-8")

            with (
                patch.object(pl, "FigureCanvasAscii", Canvas),
                patch.object(pl, "_ascii_prepare"),
                patch.object(pl._plt, "close"),
            ):
                self.assertEqual(pl._save_ascii_fig(fig, path), str(path))
            self.assertEqual(path.read_text(encoding="utf-8"), "ascii")

            path2 = Path(tmp) / "b" / "out.txt"
            fake = SimpleNamespace(
                canvas=SimpleNamespace(
                    print_txt=lambda target: Path(target).write_text(
                        "fallback", encoding="utf-8"
                    )
                )
            )
            with (
                patch.object(pl, "FigureCanvasAscii", side_effect=RuntimeError("boom")),
                patch.object(pl, "_ascii_prepare"),
                patch.object(pl._plt, "close"),
            ):
                self.assertEqual(pl._save_ascii_fig(fake, path2), str(path2))
            self.assertEqual(path2.read_text(encoding="utf-8"), "fallback")

    def test_save_fig_uses_ascii_for_non_image_suffix(self):
        from types import SimpleNamespace

        fig = SimpleNamespace()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "out.txt"
            with (
                patch.object(pl, "_ascii_canvas", return_value=False),
                patch.object(pl, "_is_ascii_backend", return_value=True),
                patch.object(pl, "_save_ascii_fig", return_value=str(path)) as save,
            ):
                self.assertEqual(pl._save_fig(fig, path), str(path))
            save.assert_called_once_with(fig, path)

    def test_save_fig_falls_back_when_backend_probe_fails(self):
        from types import SimpleNamespace

        fig = SimpleNamespace(savefig=Mock())
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "out.txt"
            with (
                patch.object(pl, "_ascii_canvas", return_value=False),
                patch.object(pl._plt, "get_backend", side_effect=RuntimeError("boom")),
                patch.object(pl._plt, "close"),
            ):
                self.assertEqual(pl._save_fig(fig, path), str(path))
        fig.savefig.assert_called_once_with(path)

    def test_save_ascii_fig_appends_detached_legend(self):
        import io
        from contextlib import redirect_stdout
        from types import SimpleNamespace

        fig = SimpleNamespace(_perf_ascii_legend=["a", "b"])
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "out.txt"

            class Canvas:
                def __init__(self, _fig):
                    pass

                def print_txt(self, target):
                    Path(target).write_text("chart\n", encoding="utf-8")

            with (
                patch.object(pl, "FigureCanvasAscii", Canvas),
                patch.object(pl, "_ascii_prepare"),
                patch.object(pl._plt, "close"),
            ):
                pl._save_ascii_fig(fig, path)
            self.assertEqual(
                path.read_text(encoding="utf-8"), "chart\n\nlegend:\n  - a\n  - b\n"
            )
            out = io.StringIO()
            with (
                patch.object(pl, "_ascii_canvas", return_value=True),
                redirect_stdout(out),
            ):
                pl._print_ascii_legend(fig)
            self.assertEqual(out.getvalue(), "\nlegend:\n  - a\n  - b\n")

    def test_save_ascii_fig_raises_without_a_printer(self):
        from types import SimpleNamespace

        fig = SimpleNamespace()
        with tempfile.TemporaryDirectory() as tmp:
            with (
                patch.object(pl, "FigureCanvasAscii", side_effect=RuntimeError("boom")),
                patch.object(pl, "_ascii_prepare"),
                patch.object(pl._plt, "close"),
            ):
                with self.assertRaises(RuntimeError):
                    pl._save_ascii_fig(fig, Path(tmp) / "out.txt")

    def test_show_flow_tolerates_missing_canvas_hooks(self):
        fig = Mock()
        fig.canvas.draw_idle.side_effect = RuntimeError("idle")
        ax = Mock()
        with (
            patch.object(pl._plt, "subplots", return_value=(fig, ax)),
            patch.object(pl, "_is_window_backend", return_value=True),
            patch.object(pl, "_draw_flow") as draw,
            patch.object(pl, "_show_or_save") as show,
        ):
            pl._show_flow({"nodes": [], "edges": []})
        draw.assert_called_once_with(ax, {"nodes": [], "edges": []})
        show.assert_called_once_with(fig, None)
        fig.canvas.manager.show.assert_called_once_with()

    def test_plot_flow_groups_shows_chart_without_output(self):
        graph = {"nodes": [{"id": 1, "lines": ["a"]}], "edges": []}
        with (
            patch.object(pl, "_flow_for", return_value=graph),
            patch.object(pl, "_show_flow") as show,
        ):
            saved = pl._plot_flow_groups(
                pd.DataFrame({"a": [1]}), [["cfg"]], None, True
            )
        self.assertEqual(saved, [])
        show.assert_called_once_with(graph)

    def test_window_backend_falls_back_to_agg(self):
        from types import SimpleNamespace

        mpl = SimpleNamespace(
            get_backend=Mock(side_effect=RuntimeError("boom")),
            use=Mock(),
            rcParamsDefault={},
        )
        with (
            patch.object(pl, "_is_window_backend", return_value=False),
            patch.object(pl, "_window_backend_available", return_value=False),
        ):
            self.assertEqual(pl._window_backend(mpl), "agg")


class TestFlowFromFrame(unittest.TestCase):
    def test_empty_and_invalid(self):
        from perf.plot import _empty_flow, _flow_from_frame  # pylint: disable=import-error,no-name-in-module

        self.assertEqual(_flow_from_frame(None), _empty_flow())
        self.assertEqual(_flow_from_frame(pd.DataFrame()), _empty_flow())
        df = pd.DataFrame(
            {
                "address": ["0x1000", "bad", "0x1000"],
                "size": [4, 4, 8],
                "encoding": ["90", "90", "90"],
                "assembly-intel": ["mov eax, 1", "nop", "mov eax, 2"],
            }
        )
        flow = _flow_from_frame(df)
        self.assertEqual(len(flow["nodes"]), 1)
        self.assertEqual(flow["nodes"][0]["address"], 0x1000)

    def test_flow_does_not_strip_legacy_flow_prefixes(self):
        from perf.plot import _flow_from_frame  # pylint: disable=import-error,no-name-in-module

        df = pd.DataFrame(
            {
                "address": [0x1000, 0x1002],
                "size": [2, 1],
                "encoding": ["90 90", "c3"],
                "assembly-intel": ["| test edi, 1", "| | ret"],
            }
        )
        flow = _flow_from_frame(df)
        text = "\n".join(
            line for node in flow["nodes"] for line in node.get("lines") or ()
        )
        self.assertIn("| test edi, 1", text)


class TestPlotPerformancePaths(_PlotTestBase):
    def test_nonnegative_sd_negative_values_are_ordered_nonnegative(self):
        lo, hi = pl._nonnegative_sd([-10.0, -12.0])
        self.assertGreaterEqual(lo, 0.0)
        self.assertGreaterEqual(hi, lo)
        self.assertEqual((lo, hi), (0.0, 0.0))

    def test_proxy_legend_entries_uses_palette_and_fallback_colors(self):
        extras = {"cycles": {"hue_order": ["a", "b"]}}
        entries = pl._proxy_legend_entries(
            extras, ["b", "c"], {"a": "red", "b": "blue"}
        )
        self.assertEqual(list(entries), ["a", "b", "c"])
        self.assertEqual(entries["a"].get_color(), "red")
        self.assertEqual(entries["b"].get_color(), "blue")
        plain = pl._proxy_legend_entries({}, ["x"], None)
        self.assertIn("x", plain)

    @patch("perf.plot._plt.show")
    def test_many_group_line_and_scatter_use_fast_path_with_legend(self, _show):

        df = pd.DataFrame(
            {
                "name": [f"g{i:02d}" for i in range(30) for _ in range(4)],
                "samples": [0, 1, 2, 3] * 30,
                "cycles": [float(i) for i in range(120)],
                "instructions": [float(i * 2) for i in range(120)],
            }
        )
        for chart in ("line", "scatter"):
            with self.subTest(chart=chart):
                try:
                    pl.plot(df, [chart], ["cycles"], groupby=["name"])
                    fig = plt.gcf()
                    self.assertTrue(fig.axes[0].lines or fig.axes[0].collections)
                    self.assertEqual(
                        [text.get_text() for text in fig.legends[0].get_texts()],
                        [f"g{i:02d}" for i in range(30)],
                    )
                finally:
                    plt.close("all")

    @patch("perf.plot._plt.show")
    def test_fast_xy_handles_large_ungrouped_and_fallback_group_paths(self, _show):

        large = pd.DataFrame(
            {
                "name": ["a"] * 2100,
                "samples": range(2100),
                "cycles": [float(i) for i in range(2100)],
            }
        )
        for chart in ("line", "scatter"):
            with self.subTest(chart=chart, group="none"):
                try:
                    pl.plot(large, [chart], ["cycles"], groupby=[])
                    self.assertTrue(plt.gcf().axes)
                finally:
                    plt.close("all")
        grouped = large.head(40)
        for chart in ("line", "scatter"):
            with self.subTest(chart=chart, group="fallback"):
                try:
                    pl.plot(grouped, [chart], ["cycles"], groupby=["name"])
                    self.assertTrue(plt.gcf().axes)
                finally:
                    plt.close("all")

    @patch("perf.plot._plt.show")
    def test_many_group_ecdf_medians_use_grouped_path(self, _show):

        df = pd.DataFrame(
            {
                "name": [f"g{i}" for i in range(8) for _ in range(4)],
                "cycles": [float(i) for i in range(32)],
            }
        )
        try:
            pl.plot(df, ["ecdf"], ["cycles"], groupby=["name"], config={"logx": False})
            ax = plt.gcf().axes[0]
            dotted = [line for line in ax.lines if line.get_linestyle() == ":"]
            self.assertEqual(len(dotted), 24)
        finally:
            plt.close("all")

    def test_fit_legend_below_skips_tall_large_legend_candidates(self):

        fig, _ = plt.subplots(figsize=(6, 4))
        try:
            labels = [f"group-{i:03d}-long-name" for i in range(100)]
            handles = [plt.Line2D([], [], label=label) for label in labels]
            leg, _bbox, ncol, fontsize, fitted = pl._fit_legend_below(
                fig, handles, labels, 1, 6, 100, None, 0.5
            )
            self.assertIsNotNone(leg)
            self.assertEqual(fontsize, 6)
            self.assertEqual(ncol, 8)
            self.assertLess(len(fitted), len(labels))
        finally:
            plt.close(fig)

    def test_move_legend_below_jumps_ncol_for_many_labels(self):
        fig = Mock()
        fig.get_size_inches.return_value = (10, 5)
        fig.dpi = 100
        fig.axes = []
        fig.legends = []
        narrow = Mock()
        narrow.get_window_extent.return_value = types.SimpleNamespace(
            width=200, height=50, x0=0, x1=200, y0=0, y1=50
        )
        wide = Mock()
        wide.get_window_extent.return_value = types.SimpleNamespace(
            width=5000, height=50, x0=0, x1=5000, y0=0, y1=50
        )
        wide.remove = Mock()
        fig.legend.side_effect = [wide, narrow]
        labels = [f"g{i}" for i in range(40)]
        with patch.object(pl, "_legend_below_ncol", return_value=6):
            leg = pl._move_legend_below(fig, [1] * 40, labels)
        self.assertIs(leg, narrow)
        self.assertGreaterEqual(wide.remove.call_count, 1)

    def test_ensure_backend_skips_reapply_when_already_selected(self):
        import matplotlib

        with (
            patch.object(matplotlib, "get_backend", return_value="Agg"),
            patch.object(matplotlib, "use") as use,
        ):
            self.assertEqual(pl._ensure_backend("Agg"), "Agg")
        use.assert_not_called()


if __name__ == "__main__":
    unittest.main()


class TestPlotAuditRegressions(unittest.TestCase):
    def test_query_sixel_support_restores_nested_cc_mode(self):
        attrs = [0, 0, 0, 0, 0, 0, [5, 6, 7, 8, 9, 10, 0]]
        with (
            patch("os.open", return_value=99),
            patch("termios.tcgetattr", return_value=attrs),
            patch("termios.tcsetattr") as setattr,
            patch("os.write"),
            patch("select.select", return_value=([99], [], [])),
            patch("os.read", side_effect=[b"\x1b[?4c"]),
            patch("os.close"),
        ):
            self.assertTrue(pl._query_sixel_support(timeout=1.0))
        restored = setattr.call_args_list[-1].args[2]
        self.assertEqual(restored[6], attrs[6])
        self.assertEqual(attrs[6][6], 0)

    def test_fresh_plot_config_exposes_defaults(self):
        config = pl.PlotConfig()
        params = config.config
        self.assertEqual(params["figure.figsize"], (25, 20))
        self.assertTrue(params["axes.grid"])

    def test_plot_requires_a_dataframe(self):
        with self.assertRaisesRegex(ValueError, "pandas DataFrame"):
            pl.plot(None)


class TestPlotHelpers(unittest.TestCase):
    def test_has_auto_rows_sample_cap_and_notebook_shell(self):
        import builtins
        from types import SimpleNamespace

        class BadString:
            def __str__(self):
                return self._bad()

            def _bad(self):
                raise RuntimeError("bad")

        self.assertFalse(pl._has_auto_rows([BadString()]))
        self.assertTrue(pl._has_auto_rows(["auto"]))
        self.assertEqual(pl._sample_cap([[42]]), 10000)
        self.assertEqual(pl._sample_cap(["swarm"]), 1000)
        self.assertEqual(pl._sample_cap(["violin"]), 5000)
        with patch.object(builtins, "get_ipython", lambda: None, create=True):
            self.assertIsNone(pl._notebook_shell())
        shell = SimpleNamespace(kernel=object())
        with patch.object(builtins, "get_ipython", lambda: shell, create=True):
            self.assertIs(pl._notebook_shell(), shell)
        with patch.object(
            builtins, "get_ipython", side_effect=RuntimeError("bad"), create=True
        ):
            self.assertIsNone(pl._notebook_shell())


class TestPltBranchCoverage(unittest.TestCase):
    def setUp(self):
        pl._ensure_backend("Agg")
        patcher = patch.object(pl, "_ensure_backend", return_value="Agg")
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_ascii_log_axes_real_axes(self):
        from matplotlib.patches import PathPatch

        _fig, ax = plt.subplots()
        try:
            ax.set_xscale("log")
            ax.set_yscale("log")
            ax.plot([1, 10, 100], [1, 10, 100])
            ax.scatter([10, 100], [10, 100])
            ax.bar([10], [90], bottom=10)
            ax.add_patch(PathPatch(_mpl_path_test()))
            pl._ascii_log_axes(ax, update_axis=False)
            line = ax.lines[0]
            import numpy as _np

            self.assertTrue(_np.allclose(line.get_xdata(), [0.0, 1.0, 2.0], atol=1e-9))
            self.assertEqual(ax.get_xscale(), "log")
            _fig2, ax2 = plt.subplots()
            ax2.plot([1, 10], [1, 10])
            pl._ascii_log_axes(ax2)
            self.assertEqual(ax2.get_xscale(), "linear")
        finally:
            plt.close("all")

    def test_ascii_log_axes_mock_failures(self):
        from types import SimpleNamespace

        bad = SimpleNamespace(
            get_xscale=Mock(side_effect=RuntimeError("boom")),
        )
        pl._ascii_log_axes(bad)
        bad_lim = SimpleNamespace(
            get_xscale=lambda: "log",
            get_yscale=lambda: "linear",
            get_xlim=Mock(side_effect=RuntimeError("boom")),
            get_ylim=lambda: (1, 10),
        )
        pl._ascii_log_axes(bad_lim)
        ax = Mock()
        ax.get_xscale.return_value = "log"
        ax.get_yscale.return_value = "log"
        ax.get_xlim.return_value = (1, 100)
        ax.get_ylim.return_value = (1, 100)
        ax.get_xticks.side_effect = RuntimeError("boom")
        ax.get_yticks.return_value = [1, 10, 100]
        ax.lines = []
        ax.collections = []
        ax.patches = []
        pl._ascii_log_axes(ax)
        ax.set_xscale.assert_called_once_with("linear")
        ax.set_yscale.assert_called_once_with("linear")

    def test_fast_grouped_xy_variants(self):
        df = pd.DataFrame(
            {
                "x": [0, 1, 2, 3],
                "cycles": [10, 20, 30, 40],
                "name": ["a", "a", "b", "b"],
            }
        )
        _fig, ax = plt.subplots()
        try:
            out = pl._fast_grouped_xy(
                df,
                "cycles",
                "name",
                {"a": "red"},
                ["a", "b", "ghost"],
                "x",
                False,
                {"ax": ax},
            )
            self.assertIs(out, ax)
            self.assertEqual(len(ax.lines), 2)
            _fig2, ax2 = plt.subplots()
            out = pl._fast_grouped_xy(
                df, "cycles", "missing", None, None, "x", True, {"ax": ax2}
            )
            self.assertIs(out, ax2)
            self.assertTrue(ax2.collections)
            _fig3, ax3 = plt.subplots()
            out = pl._fast_grouped_xy(
                df, "cycles", None, None, None, "nope", False, {"ax": ax3}
            )
            self.assertIs(out, ax3)
            self.assertTrue(ax3.lines)
        finally:
            plt.close("all")
        with patch.object(pl._plt, "gca", side_effect=RuntimeError("no ax")):
            self.assertIsNone(
                pl._fast_grouped_xy(df, "cycles", None, None, None, "x", False, {})
            )
        mock_ax = Mock()
        mock_ax.set_ylabel.side_effect = RuntimeError("boom")
        with patch.object(pl, "_xaxis", side_effect=RuntimeError("bad x")):
            out = pl._fast_grouped_xy(
                df, "cycles", None, None, None, "x", False, {"ax": mock_ax}
            )
        self.assertIs(out, mock_ax)
        mock_ax.plot.assert_called()
        _fig4, ax4 = plt.subplots()
        try:
            with patch.object(pl.pd, "unique", side_effect=RuntimeError("boom")):
                out = pl._fast_grouped_xy(
                    df, "cycles", "name", None, None, "x", False, {"ax": ax4}
                )
            self.assertIs(out, ax4)
            self.assertFalse(ax4.lines)
        finally:
            plt.close("all")

    def test_ecdf_medians_stats_and_fallback_paths(self):
        _fig, ax = plt.subplots()
        try:
            df = pd.DataFrame(
                {
                    "name": [
                        "a",
                        "b",
                        "c",
                        "d",
                        "e",
                        "f",
                        "a",
                        "b",
                        "c",
                        "d",
                        "e",
                        "f",
                    ],
                    "cycles": [
                        1.0,
                        2.0,
                        3.0,
                        4.0,
                        5.0,
                        6.0,
                        1.5,
                        2.5,
                        3.5,
                        4.5,
                        5.5,
                        6.5,
                    ],
                }
            )
            pl._ecdf_medians(
                df,
                "cycles",
                ax,
                group="name",
                palette={"a": "red"},
                hue_order=["a", "b", "c", "d", "e", "f", "ghost"],
            )
            self.assertTrue(ax.lines)
            _fig2, ax2 = plt.subplots()
            with patch.object(pl.pd, "DataFrame", side_effect=RuntimeError("boom")):
                pl._ecdf_medians(df, "cycles", ax2, group="name", hue_order=["a", "b"])
            self.assertTrue(ax2.lines)
            _fig3, ax3 = plt.subplots()
            pl._ecdf_medians(df, "cycles", ax3)
            self.assertTrue(ax3.lines)
        finally:
            plt.close("all")

    def test_ecdf_medians_grouped_failure_path(self):
        class _BadSeries(pd.Series):
            @property
            def _constructor(self):
                return _BadSeries

            # pylint: disable-next=overridden-final-method
            def astype(self, *args, **kwargs):
                raise RuntimeError("boom")

        class _BadFrame(pd.DataFrame):
            @property
            def _constructor(self):
                return _BadFrame

            @property
            def _constructor_sliced(self):
                return _BadSeries

        _fig, ax = plt.subplots()
        try:
            df = _BadFrame({"name": ["a", "a", "b"], "cycles": [1.0, 3.0, 10.0]})
            pl._ecdf_medians(df, "cycles", ax, group="name", hue_order=["a", "b"])
            self.assertTrue(ax.lines)
        finally:
            plt.close("all")

    def test_style_axes_variants(self):
        _fig, ax = plt.subplots()
        try:
            rc = {
                "axes.spines.top": False,
                "axes.spines.right": True,
                "axes.grid": True,
                "grid.color": "red",
                "grid.linestyle": "-",
                "grid.alpha": 0.5,
                "grid.linewidth": 1.0,
            }
            with patch.object(pl._plt, "rcParams", rc):
                pl._style_axes(ax)
            self.assertFalse(ax.spines["top"].get_visible())
            self.assertTrue(ax.spines["right"].get_visible())
            from types import SimpleNamespace

            bare_ax = SimpleNamespace(spines={}, set_axisbelow=Mock(), grid=Mock())
            with patch.object(pl._plt, "rcParams", rc):
                pl._style_axes(bare_ax)
            bare_ax.set_axisbelow.assert_called_once_with(True)
            bad_rc = Mock()
            bad_rc.get.side_effect = RuntimeError("boom")
            with patch.object(pl._plt, "rcParams", bad_rc):
                pl._style_axes(ax)
            with patch.object(pl._plt, "rcParams", {"axes.grid": False}):
                pl._style_axes(ax)
            self.assertFalse(ax.xaxis.get_gridlines()[0].get_visible())
        finally:
            plt.close("all")

    def test_resolve_x_series_paths(self):
        df = pd.DataFrame({"cycles": [10, 20], "rdi": [1, 2]})
        self.assertIsNone(pl._resolve_x_series(df, None))
        self.assertEqual(list(pl._resolve_x_series(df, "cycles")), [10, 20])

        def canon(value):
            return "cycles" if value == "data.cycles" else value

        with patch.object(pl, "_canonical_data_col", side_effect=canon):
            series = pl._resolve_x_series(df, "data.cycles")
        self.assertEqual(series.name, "data.cycles")
        self.assertEqual(list(series), [10, 20])

        def canon2(value):
            return "canon" if value in ("data.cycles", "cycles") else value

        with patch.object(pl, "_canonical_data_col", side_effect=canon2):
            series = pl._resolve_x_series(df, "data.cycles")
        self.assertEqual(list(series), [10, 20])
        alias_series = pd.Series([7, 8], name="data.foo")
        with patch.object(
            pl, "_alias_data_columns", return_value={"data.foo": alias_series}
        ):
            self.assertIs(pl._resolve_x_series(df, "data.foo"), alias_series)
        with (
            patch.object(
                pl,
                "_canonical_data_col",
                side_effect=lambda v: "canonfoo" if v == "data.foo" else v,
            ),
            patch.object(
                pl, "_alias_data_columns", return_value={"canonfoo": alias_series}
            ),
        ):
            self.assertIs(pl._resolve_x_series(df, "data.foo"), alias_series)
        dated = df.copy()
        dated.attrs["data"] = {"reg": {"rdi": 5}}
        series = pl._resolve_x_series(dated, "data.rdi")
        self.assertEqual(list(series), [5, 5])
        import perf.bench as bench_mod

        with patch.object(
            bench_mod, "config_param_columns", return_value={"config.x": 9}
        ):
            series = pl._resolve_x_series(df, "config.x")
        self.assertEqual(list(series), [9, 9])
        series = pl._resolve_x_series(df, "cycles * 2")
        self.assertEqual(list(series), [20, 40])
        with self.assertRaises(KeyError):
            pl._resolve_x_series(df, "missing")

    def test_window_backend_paths(self):
        from types import SimpleNamespace

        fake = SimpleNamespace(
            get_backend=Mock(return_value="TkAgg"),
            use=Mock(),
            rcParamsDefault={"backend": "agg"},
        )
        self.assertEqual(pl._window_backend(fake), "TkAgg")
        fake.get_backend = Mock(side_effect=RuntimeError("bad"))
        self.assertEqual(pl._window_backend(fake), "agg")
        fake.get_backend = Mock(return_value="agg")
        fake.rcParamsDefault = {"backend": "qt5agg"}
        with (
            patch.object(pl, "_is_window_backend", side_effect=lambda n: n == "qt5agg"),
            patch.object(pl, "_window_backend_available", return_value=False),
        ):
            self.assertEqual(pl._window_backend(fake), "qt5agg")
        fake.rcParamsDefault = {"backend": "agg"}
        fake.use = Mock(side_effect=RuntimeError("bad"))
        with patch.object(pl, "_is_window_backend", side_effect=lambda n: n == "qtagg"):
            self.assertEqual(pl._window_backend(fake), "agg")

        class _BadRc:
            @property
            def interactive_bk(self):
                raise RuntimeError("bad")

        fake.get_backend = Mock(side_effect=RuntimeError("bad"))
        with patch.object(pl, "rcsetup", _BadRc()):
            with patch.object(
                pl, "_is_window_backend", side_effect=lambda n: n == "qtagg"
            ):
                self.assertEqual(pl._window_backend(fake), "agg")

    def test_draw_flow_layout_failure_and_sixel_without_size(self):
        df = pd.DataFrame(
            {
                "address": [0x1000, 0x1010],
                "size": [2, 1],
                "encoding": ["90 90", "c3"],
                "assembly-intel": ["nop", "ret"],
            }
        )
        graph = pl._flow_from_frame(df)
        _fig, ax = plt.subplots()
        try:
            with patch.object(
                pl, "_flow_display_layout", side_effect=RuntimeError("bad")
            ):
                pl._draw_flow(ax, graph)
            self.assertTrue(ax.texts)
            self.assertFalse(ax.axison)
            _fig2, ax2 = plt.subplots()
            with (
                patch.object(
                    pl._plt,
                    "get_backend",
                    return_value="module://matplotlib_backend_sixel",
                ),
                patch.object(pl, "_available_inches", return_value=None),
                patch.object(pl, "_is_sixel_backend", return_value=True),
            ):
                pl._draw_flow(ax2, graph)
            self.assertTrue(ax2.patches)
        finally:
            plt.close("all")

    def test_ensure_group_fallback_paths(self):
        df = pd.DataFrame({"a": ["x", "y"], "b": ["u", "v"], "v": [1, 2]})
        real_group_series = pl._data._group_series
        calls = []

        def flaky(series):
            calls.append(1)
            if len(calls) <= 1:
                raise RuntimeError("boom")
            return real_group_series(series)

        with patch.object(pl._data, "_group_series", side_effect=flaky):
            out, label = pl.ensure_group(df, ["a", "b"])
        self.assertEqual(label, "a/b")
        self.assertEqual(list(out["a/b"]), ["x/u", "y/v"])


def _mpl_path_test():
    from matplotlib.path import Path as _Path

    return _Path([(0, 0), (1, 1)])
