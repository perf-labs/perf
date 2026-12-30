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

import importlib.machinery
import importlib.util
import io
import json
import math
import os
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import pandas as pd

import perf.cmp as comp
from perf.cmp import (
    bootstrap_ci,
    clt_test,
    compare,
    gmean_bootstrap_ci,
    gmean_welch_ttest,
    permutation_test,
    welch_ttest,
    z_critical,
)


def _cli():
    path = Path(__file__).resolve().parent.parent / "bin" / "perf-compare"
    loader = importlib.machinery.SourceFileLoader("perfcli_cmp", str(path))
    spec = importlib.util.spec_from_loader("perfcli_cmp", loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


cli = _cli()


def _df(seed=0):
    rng = np.random.default_rng(seed)
    base = rng.normal(100.0, 5.0, 100)
    same = rng.normal(100.0, 5.0, 100)
    faster = rng.normal(80.0, 5.0, 100)
    return pd.DataFrame(
        {
            "file": ["a.out@hash"] * 300,
            "name": ["base"] * 100 + ["same"] * 100 + ["fast"] * 100,
            "mode": ["latency"] * 300,
            "samples": list(range(100)) * 3,
            "cycles": np.concatenate([base, same, faster]),
        }
    )


def _file_df(seed=0):
    df = _df(seed=seed)
    df = df.copy()
    df["file"] = (["base"] * 100 + ["same"] * 100 + ["fast"] * 100).copy()
    df["name"] = "f"
    return df


class TestCompareInputs(unittest.TestCase):
    def test_t_critical_validation(self):
        with self.assertRaises(ValueError):
            comp.t_critical(alpha=0)
        self.assertTrue(math.isfinite(comp.t_critical(alpha=0.05, df=1.0)))
        self.assertAlmostEqual(
            comp.t_critical(alpha=0.05, df=float("inf")),
            comp.z_critical(0.05),
            places=12,
        )

    def test_permutation_test_invalid_inputs(self):
        self.assertTrue(math.isnan(comp.permutation_test([], [1])))
        with patch("perf.cmp._permutation_p", return_value=object()):
            self.assertTrue(math.isnan(comp.permutation_test([1, 2, 3], [1, 2, 3])))

    def test_bootstrap_ci(self):
        a = [1, 2, 3, 4, 5]
        b = [2, 3, 4, 5, 6]
        lo, hi = comp.bootstrap_ci(a, b, alpha=0.1, resamples=200)
        self.assertTrue(math.isfinite(lo) and math.isfinite(hi))
        lo2, hi2 = comp.gmean_bootstrap_ci(
            [1, 2, 3, 4], [2, 3, 4, 5], alpha=0.1, resamples=200
        )
        self.assertTrue(math.isfinite(lo2) and math.isfinite(hi2))

    def test_clt_test_zero_mean(self):
        r = comp.clt_test([1, 1, 1], [1, 1, 1])
        self.assertIn("p_value", r)
        r2 = comp.clt_test([0, 0, 0, 0], [1, 1, 1, 1], alpha=0.1)
        self.assertIn("diff_pct", r2)

    def test_compare_validation(self):
        df = _df()
        with self.assertRaises(ValueError):
            comp.compare(df, correction="nope")
        with self.assertRaises(ValueError):
            comp.compare(df.rename(columns={"name": "x"}), variant="name")
        with self.assertRaises(ValueError):
            comp.compare(
                pd.DataFrame(
                    {
                        "file": ["a", "b"],
                        "name": ["x", "y"],
                        "mode": ["latency", "latency"],
                    }
                )
            )

    def test_compare_missing_baseline(self):
        df = pd.DataFrame(
            {
                "file": ["a"] * 4,
                "name": ["only"] * 4,
                "mode": [np.nan, np.nan, np.nan, np.nan],
                "cycles": [1.0, 2.0, 3.0, 4.0],
            }
        )
        with self.assertRaises(ValueError):
            comp.compare(df, baseline="missing")

    def test_pvalue_adjustment(self):
        self.assertEqual(comp._adjust_pvalues([], "holm"), [])
        self.assertEqual(len(comp._adjust_pvalues([0.01, 0.2], "bh")), 2)
        self.assertEqual(comp._adjust_pvalues([0.01, 0.2], "none"), [0.01, 0.2])

    def test_compare_groupby_and_unknown_event(self):
        df = _df()
        r = comp.compare(df, groupby="file,name,mode")
        self.assertFalse(r.empty)
        with self.assertRaises(ValueError):
            comp.compare(df, event="__nope__")

    def test_compare_event_name_and_sym_dataframe(self):
        df = _df()
        r = comp.compare(df, event="cycles", baseline="base")
        self.assertFalse(r.empty)
        df2 = pd.DataFrame(
            {
                "file": ["a"] * 4 + ["b"] * 4,
                "sym": ["s"] * 8,
                "mode": ["record"] * 8,
                "instructions": [1, 2, 3, 4, 2, 3, 4, 5],
            }
        )
        r2 = comp.compare(df2, baseline="a")
        self.assertIn("event", r2.columns)

    def test_bootstrap_ci_identical(self):
        lo, hi = comp.bootstrap_ci([1.0, 1.0, 1.0], [1.0, 1.0, 1.0], resamples=50)
        self.assertEqual((lo, hi), (0.0, 0.0))

    def test_permutation_test_identical(self):
        p = comp.permutation_test([1.0, 1.0, 1.0], [1.0, 1.0, 1.0], permutations=50)
        self.assertTrue(math.isnan(p) or (0.0 <= p <= 1.0))

    def test_welch_and_gmean_small_samples(self):
        self.assertTrue(math.isnan(comp.welch_ttest([1.0], [2.0])["p_value"]))
        self.assertTrue(math.isnan(comp.gmean_welch_ttest([1.0], [2.0])["p_value"]))
        r = comp.welch_ttest([0.0, 0.0, 0.0], [1.0, 1.0, 1.0], alpha=0.1)
        self.assertIn("diff_pct", r)

    def test_clt_bootstrap_failure_falls_back(self):
        with patch("perf.cmp._bootstrap_ci", side_effect=RuntimeError("boom")):
            r = comp.clt_test([1, 2, 3, 4], [2, 3, 4, 5], alpha=0.1)
        self.assertIn("ci_low", r)

    def test_t_critical_finite_df(self):
        self.assertGreater(comp.t_critical(alpha=0.05, df=10), 2.0)

    def test_compare_stratified_rows(self):
        df = pd.DataFrame(
            {
                "file": ["a"] * 20 + ["b"] * 20,
                "name": ["n"] * 40,
                "mode": ["latency"] * 40,
                "data.size": ([1] * 10 + [2] * 10) * 2,
                "cycles": list(range(20)) + list(range(5, 25)),
            }
        )
        r = comp.compare(df)
        self.assertFalse(r.empty)

    def test_compare_strata_and_holm_adjustment(self):
        df = pd.DataFrame(
            {
                "file": ["a"] * 40 + ["b"] * 40,
                "name": ["n"] * 80,
                "mode": ["latency"] * 80,
                "data.size": ([1] * 20 + [2] * 20) * 2,
                "cycles": list(range(40)) + list(range(10, 50)),
            }
        )
        r = comp.compare(df, correction="holm")
        self.assertIn("p_adjusted", r.columns)
        self.assertTrue((r["n_a"] > 0).any())

    def test_resolve_baseline_and_can_compare(self):
        from perf.cmp import _can_compare, _resolve_baseline

        self.assertEqual(_resolve_baseline(["x", "y"], None), "x")
        self.assertEqual(_resolve_baseline(["x", "y"], "y"), "y")
        with self.assertRaises(ValueError):
            _resolve_baseline(["x", "y"], "z")
        self.assertFalse(_can_compare([1], [1, 2]))


class TestNorm(unittest.TestCase):
    def test_critical(self):
        self.assertAlmostEqual(z_critical(0.05), 1.96, places=2)
        self.assertGreater(z_critical(0.01), z_critical(0.05))
        with self.assertRaises(ValueError):
            z_critical(0.0)
        with self.assertRaises(ValueError):
            z_critical(1.5)


class TestZTest(unittest.TestCase):
    def test_equal_means_not_significant(self):
        rng = np.random.default_rng(1)
        a = rng.normal(50.0, 2.0, 200)
        b = rng.normal(50.0, 2.0, 200)
        r = welch_ttest(a, b)
        self.assertAlmostEqual(r["diff"], 0.0, delta=1.0)
        self.assertGreater(r["p_value"], 0.05)
        self.assertFalse(r["significant"])

    def test_shifted_means_significant(self):
        rng = np.random.default_rng(2)
        a = rng.normal(100.0, 5.0, 200)
        b = rng.normal(110.0, 5.0, 200)
        r = welch_ttest(a, b)
        self.assertAlmostEqual(r["diff"], 10.0, delta=2.0)
        self.assertLess(r["p_value"], 0.05)
        self.assertTrue(r["significant"])

    def test_identical_constants(self):
        r = welch_ttest([5.0, 5.0, 5.0], [5.0, 5.0, 5.0])
        self.assertEqual(r["diff"], 0.0)
        self.assertEqual(r["p_value"], 1.0)
        self.assertEqual((r["ci_low"], r["ci_high"]), (0.0, 0.0))
        self.assertFalse(r["significant"])

    def test_different_constants_not_significant_below_permutation_floor(self):
        r = clt_test([5.0, 5.0, 5.0], [6.0, 6.0, 6.0])
        self.assertGreaterEqual(r["p_value"], 0.05)
        self.assertFalse(r["significant"])
        self.assertAlmostEqual(r["diff_pct"], 20.0)

    def test_different_constants_significant_with_enough_samples(self):
        r = welch_ttest([5.0] * 30, [6.0] * 30)
        self.assertLess(r["p_value"], 0.05)
        self.assertTrue(r["significant"])
        self.assertEqual(r["df"], float("inf"))

    def test_nan_guarded(self):
        r = welch_ttest([], [])
        self.assertTrue(math.isnan(r["p_value"]))
        self.assertFalse(r["significant"])

    def test_diff_pct(self):
        r = welch_ttest([100.0] * 10, [110.0] * 10)
        self.assertAlmostEqual(r["diff_pct"], 10.0)


class TestGmeanZTest(unittest.TestCase):
    def test_equal_geomeans_not_significant(self):
        rng = np.random.default_rng(1)
        a = rng.lognormal(4.0, 0.2, 200)
        b = rng.lognormal(4.0, 0.2, 200)
        r = gmean_welch_ttest(a, b)
        self.assertGreater(r["p_value"], 0.05)
        self.assertFalse(r["significant"])

    def test_shifted_geomeans_significant(self):
        rng = np.random.default_rng(2)
        a = rng.lognormal(4.0, 0.1, 200)
        b = rng.lognormal(4.2, 0.1, 200)
        r = gmean_welch_ttest(a, b)
        self.assertLess(r["p_value"], 0.05)
        self.assertTrue(r["significant"])
        self.assertAlmostEqual(r["diff_pct"], (np.e**0.2 - 1) * 100.0, delta=5.0)

    def test_non_positive_guarded(self):
        r = gmean_welch_ttest([1.0, 2.0], [0.0, -1.0])
        self.assertTrue(math.isnan(r["p_value"]))
        self.assertFalse(r["significant"])

    def test_outlier_resistant(self):
        rng = np.random.default_rng(3)
        a = rng.normal(100.0, 2.0, 100)
        b = rng.normal(100.0, 2.0, 100)
        b = np.append(b, [1000.0])
        r_mean = welch_ttest(a, b)
        r = clt_test(a, b)
        self.assertGreater(abs(r_mean["diff"]), 5.0)
        self.assertFalse(r["significant"])
        self.assertLess(abs(r["diff"]), 5.0)


class TestCltTest(unittest.TestCase):
    def test_same_distribution_not_significant(self):
        rng = np.random.default_rng(11)
        a = rng.normal(100.0, 5.0, 100)
        b = rng.normal(100.0, 5.0, 100)
        r = clt_test(a, b)
        self.assertGreater(r["p_value"], 0.05)
        self.assertFalse(r["significant"])

    def test_shifted_distribution_significant(self):
        rng = np.random.default_rng(12)
        a = rng.normal(100.0, 5.0, 100)
        b = rng.normal(120.0, 5.0, 100)
        r = clt_test(a, b)
        self.assertLess(r["p_value"], 0.05)
        self.assertTrue(r["significant"])
        self.assertAlmostEqual(r["diff"], 20.0, delta=3.0)

    def test_clt_survives_positive_check_failure(self):
        a = np.arange(1.0, 60.0)
        with patch.object(comp.np, "all", side_effect=RuntimeError("boom")):
            r = clt_test(a, a + 1.0)
        self.assertTrue(math.isfinite(r["p_value"]))
        self.assertTrue(math.isfinite(r["diff"]))

    def test_conservative_combination(self):
        rng = np.random.default_rng(13)
        a = rng.normal(100.0, 5.0, 100)
        b = rng.normal(100.0, 5.0, 100)
        r = clt_test(a, b)
        self.assertGreaterEqual(r["p_value"], r["p_mean"])
        self.assertGreaterEqual(r["p_value"], r["p_gmean"])

    def test_ci_matches_the_conservative_verdict(self):

        fake_mean = {
            "n_a": 60,
            "n_b": 60,
            "mean_a": 100.0,
            "mean_b": 101.0,
            "std_a": 2.0,
            "std_b": 2.0,
            "se_a": 0.2,
            "se_b": 0.2,
            "diff": 1.0,
            "diff_pct": 1.0,
            "se_diff": 1.0,
            "z": 1.0,
            "p_value": 0.09,
            "significant": False,
            "ci_low": -1.0,
            "ci_high": 3.0,
        }
        fake_geo = {
            "n_a": 60,
            "n_b": 60,
            "gmean_a": 100.0,
            "gmean_b": 102.0,
            "diff_pct": 2.0,
            "z": 2.0,
            "p_value": 0.01,
            "significant": True,
            "ci_low": 0.1,
            "ci_high": 5.0,
        }
        with (
            patch("perf.cmp.welch_ttest", return_value=fake_mean),
            patch("perf.cmp.gmean_welch_ttest", return_value=fake_geo),
        ):
            r = clt_test([1.0], [2.0])
        self.assertEqual(r["p_value"], 0.09)
        self.assertFalse(r["significant"])
        self.assertLessEqual(r["ci_low"], 0.0)
        self.assertGreaterEqual(r["ci_high"], 0.0)

    def test_single_outlier_not_significant(self):
        rng = np.random.default_rng(14)
        a = rng.normal(100.0, 2.0, 100)
        b = rng.normal(100.0, 2.0, 100)
        b = np.append(b, [500.0])
        r = clt_test(a, b)
        self.assertFalse(r["significant"])

    def test_zero_mean_returns_nan_diff(self):
        r = clt_test(pd.Series([0.0] * 40), pd.Series([0.0] * 40))
        self.assertTrue(pd.isna(r["diff"]))
        self.assertFalse(r["significant"])


class TestStatValidation(unittest.TestCase):
    def test_ndtri_invalid_and_tails(self):
        from perf.cmp import _ndtri

        with self.assertRaises(ValueError):
            _ndtri(0.0)
        with self.assertRaises(ValueError):
            _ndtri(1.0)
        self.assertLess(_ndtri(0.001), -3.0)
        self.assertGreater(_ndtri(0.999), 3.0)

    def test_clean_rejects_non_numeric(self):
        from perf.cmp import _clean

        self.assertEqual(_clean([["a"]]).size, 0)
        self.assertEqual(_clean(object()).size, 0)

    def test_clean_isfinite_failure(self):
        from perf.cmp import _clean

        with patch("numpy.isfinite", side_effect=RuntimeError("boom")):
            self.assertEqual(_clean([1.0, 2.0]).size, 0)

    def test_summarize_nan_std_guarded(self):
        from perf.cmp import _summarize

        with patch("perf.cmp._clean", return_value=np.array([np.nan, np.nan])):
            s = _summarize([1.0, 2.0])
        self.assertEqual(s["n"], 2)
        self.assertEqual(s["std"], 0.0)

    def test_single_sample_per_side_is_not_significant(self):
        r = clt_test([1.0], [2.0])
        self.assertTrue(math.isnan(r["p_value"]))
        self.assertFalse(r["significant"])
        self.assertTrue(math.isnan(r["se_a"]) and math.isnan(r["se_b"]))
        self.assertEqual(r["n_a"], 1)
        self.assertEqual(r["n_b"], 1)
        self.assertEqual(r["diff_pct"], 100.0)

    def test_two_samples_per_side_cannot_reject(self):
        r = clt_test([1.0, 1.1], [1.4, 1.5])
        self.assertFalse(math.isnan(r["p_value"]))
        self.assertGreater(r["p_value"], 0.05)
        self.assertFalse(r["significant"])

    def test_welch_from_stats_bad_inputs(self):
        from perf.cmp import _welch_from_stats

        r = _welch_from_stats("a", 1.0, 5, "b", 1.0, 5)
        self.assertTrue(math.isnan(r["diff"]))
        r = _welch_from_stats(0.0, "x", 5, 0.0, "y", 5)
        self.assertTrue(math.isnan(r["se_diff"]))

    def test_t_critical_bad_alpha(self):
        from perf.cmp import t_critical

        with self.assertRaises(ValueError):
            t_critical("bad", 10)
        with self.assertRaises(ValueError):
            t_critical(0.0, 10)

    def test_pct_ci_from_log_t_edges(self):
        from perf.cmp import _pct_ci_from_log_t

        lo, hi = _pct_ci_from_log_t("a", "b", 10)
        self.assertTrue(math.isnan(lo))
        lo, hi = _pct_ci_from_log_t(float("nan"), 0.5, 10)
        self.assertTrue(math.isnan(lo))
        self.assertEqual(_pct_ci_from_log_t(0.0, 0.0, 10), (0.0, 0.0))
        lo, hi = _pct_ci_from_log_t(1000.0, 0.0, 10)
        self.assertTrue(math.isnan(lo) and math.isnan(hi))
        with patch("perf.cmp.t_critical", return_value=float("nan")):
            lo, hi = _pct_ci_from_log_t(0.5, 0.5, 10)
        self.assertTrue(math.isnan(lo) and math.isnan(hi))

    def test_welch_bad_alpha(self):
        r = welch_ttest([1.0, 2.0, 3.0], [2.0, 3.0, 4.0], alpha="bad")
        self.assertFalse(r["significant"])

    def test_gmean_overflow_and_bad_alpha(self):
        with patch("perf.cmp.math.exp", side_effect=OverflowError("boom")):
            r = gmean_welch_ttest([1.0, 2.0], [2.0, 3.0])
        self.assertTrue(math.isnan(r["gmean_a"]))
        r = gmean_welch_ttest([1.0, 2.0, 3.0], [2.0, 3.0, 4.0], alpha="bad")
        self.assertFalse(r["significant"])

    def test_clt_partial_and_empty(self):
        r = clt_test([1.0, 2.0, 3.0], [0.0, 3.0])
        self.assertTrue(math.isfinite(r["p_mean"]))
        self.assertTrue(math.isnan(r["p_gmean"]))
        self.assertFalse(r["significant"])
        r = clt_test([], [])
        self.assertTrue(math.isnan(r["p_value"]))
        self.assertFalse(r["significant"])

    def test_clt_zero_mean_and_bad_alpha(self):
        r = clt_test([0.0, 0.0, 0.0], [0.0, 0.0, 0.0])
        self.assertFalse(r["significant"])
        r = clt_test([1.0, 2.0, 3.0], [2.0, 3.0, 4.0], alpha="bad")
        self.assertFalse(r["significant"])

    def test_resolve_baseline_edges(self):
        from perf.cmp import _resolve_baseline

        with self.assertRaises(ValueError):
            _resolve_baseline([], None)
        self.assertEqual(
            _resolve_baseline({"a/foo": True, "bar": True}, "x/foo"), "a/foo"
        )
        with patch("pathlib.Path", side_effect=RuntimeError("boom")):
            with self.assertRaises(ValueError):
                _resolve_baseline({"a": True}, "b/c")
        self.assertEqual(
            _resolve_baseline({"base-2f7fc9ad": True, "cand-9a1b2c3d": True}, "base"),
            "base-2f7fc9ad",
        )
        with self.assertRaises(ValueError):
            _resolve_baseline({"base-xyz": True}, "base")

    def test_can_compare_failure(self):
        from perf.cmp import _can_compare

        with patch("perf.cmp._clean", side_effect=RuntimeError("boom")):
            self.assertFalse(_can_compare([1.0], [2.0]))

    def test_compare_validation(self):
        with self.assertRaises(ValueError):
            compare("not-a-frame")
        df = pd.DataFrame({"mode": ["latency", "latency"], "cycles": [1.0, 2.0]})
        with self.assertRaises(ValueError):
            compare(df)
        out = compare(_df(), event="cycles")
        self.assertGreater(len(out), 0)
        out = compare(_df(), groupby="name,mode")
        self.assertGreater(len(out), 0)

    def test_compare_label_fallback(self):
        with patch("perf.cmp._text", side_effect=RuntimeError("boom")):
            out = compare(_df())
        self.assertGreater(len(out), 0)

    def test_compare_mode_branch(self):
        out = compare(_df(), groupby="name")
        self.assertGreater(len(out), 0)
        self.assertIn("latency", out["mode"].tolist())

    def test_compare_disjoint_modes_are_inconclusive(self):
        rng = np.random.default_rng(0)
        df = pd.DataFrame(
            {
                "file": ["a"] * 40,
                "name": ["base"] * 20 + ["fast"] * 20,
                "mode": ["latency"] * 20 + ["throughput"] * 20,
                "samples": list(range(20)) * 2,
                "cycles": np.concatenate(
                    [rng.normal(100, 5, 20), rng.normal(80, 5, 20)]
                ),
            }
        )
        out = compare(df, event=["cycles"], groupby="name")
        self.assertEqual(out["baseline"].unique().tolist(), ["base"])
        self.assertEqual(out["challenger"].unique().tolist(), ["fast"])
        self.assertEqual(out["mode"].unique().tolist(), [""])
        self.assertTrue(out["p_value"].isna().all())
        self.assertFalse(out["significant"].any())

    def test_compare_single_variant_groups_without_mode_are_inconclusive(self):
        rng = np.random.default_rng(0)
        df = pd.DataFrame(
            {
                "file": ["a"] * 20 + ["b"] * 20,
                "name": ["base"] * 20 + ["fast"] * 20,
                "mode": ["latency"] * 20 + ["throughput"] * 20,
                "samples": list(range(20)) * 2,
                "cycles": np.concatenate(
                    [rng.normal(100, 5, 20), rng.normal(80, 5, 20)]
                ),
            }
        )
        out = compare(df, event=["cycles"], groupby="file")
        self.assertEqual(out["baseline"].tolist(), ["base", "fast"])
        self.assertEqual(out["challenger"].tolist(), ["", ""])
        self.assertEqual(out["mode"].tolist(), ["latency", "throughput"])
        self.assertTrue(out["p_value"].isna().all())
        self.assertFalse(out["significant"].any())

    def test_compare_nan_mode_slice_is_inconclusive(self):
        rng = np.random.default_rng(5)
        df = pd.DataFrame(
            {
                "file": ["a"] * 160,
                "name": ["base"] * 80 + ["fast"] * 80,
                "mode": (["latency"] * 40 + ["throughput"] * 40) * 2,
                "samples": list(range(40)) * 4,
                "cycles": np.concatenate(
                    [
                        np.full(40, np.nan),
                        rng.normal(100, 5, 40),
                        rng.normal(100, 5, 40),
                        rng.normal(80, 5, 40),
                    ]
                ),
            }
        )
        out = compare(df, event=["cycles"], groupby="name")
        by_mode = {r["mode"]: r for _, r in out.iterrows()}
        self.assertEqual(sorted(by_mode), ["latency", "throughput"])
        self.assertTrue(math.isnan(float(by_mode["latency"]["p_value"])))
        self.assertFalse(by_mode["latency"]["significant"])
        self.assertTrue(by_mode["throughput"]["significant"])


class TestCompare(unittest.TestCase):
    def test_baseline_default_first_sorted(self):
        out = compare(_df(), event=["cycles"])
        self.assertEqual(out["baseline"].unique().tolist(), ["base"])
        self.assertEqual(sorted(out["challenger"].unique().tolist()), ["fast", "same"])
        self.assertEqual(out["mode"].unique().tolist(), ["latency"])
        self.assertNotIn("name", out.columns)

    def test_same_not_significant_fast_significant(self):
        out = compare(_df(), event=["cycles"], baseline="base")
        by_challenger = {r["challenger"]: r for _, r in out.iterrows()}
        self.assertFalse(by_challenger["same"]["significant"])
        self.assertGreater(by_challenger["same"]["p_value"], 0.05)
        fast = by_challenger["fast"]
        self.assertTrue(fast["significant"])
        self.assertLess(fast["p_value"], 0.05)
        self.assertAlmostEqual(fast["diff"], -20.0, delta=3.0)

    def test_repeated_same_runs_stable(self):
        rng = np.random.default_rng(42)
        frames = []
        for name in ("run0", "run1", "run2"):
            frames.append(
                pd.DataFrame(
                    {
                        "file": ["a.out@hash"] * 100,
                        "name": [name] * 100,
                        "mode": ["latency"] * 100,
                        "samples": list(range(100)),
                        "cycles": rng.normal(100.0, 5.0, 100),
                    }
                )
            )
        out = compare(pd.concat(frames), event=["cycles"], baseline="run0")
        self.assertFalse(out["significant"].any())

    def test_explicit_baseline(self):
        out = compare(_df(), event=["cycles"], baseline="fast")
        self.assertEqual(out["baseline"].unique().tolist(), ["fast"])
        self.assertEqual(sorted(out["challenger"].unique().tolist()), ["base", "same"])

    def test_unknown_baseline_raises(self):
        with self.assertRaises(ValueError):
            compare(_df(), event=["cycles"], baseline="nope")

    def test_single_variant_shows_baseline_without_challenger(self):
        df = _df().query('name == "base"')
        out = compare(df, event=["cycles"])
        self.assertEqual(out["baseline"].unique().tolist(), ["base"])
        self.assertEqual(out["challenger"].unique().tolist(), [""])
        self.assertFalse(out["significant"].any())
        self.assertTrue(math.isnan(float(out["p_value"].iloc[0])))

    def test_small_challenger_is_inconclusive(self):
        base = pd.DataFrame(
            {
                "mode": ["latency", "latency"],
                "cycles/operations": [1.0, 1.1],
                "operations": [1, 1],
            }
        )
        cand = pd.DataFrame(
            {
                "mode": ["latency", "latency"],
                "cycles/operations": [2.0, 2.1],
                "operations": [1, 1],
            }
        )
        out = compare(
            pd.concat([base.assign(name="base"), cand.assign(name="cand")]),
            baseline="base",
        )
        self.assertFalse(bool(out["significant"].any()))
        self.assertGreater(float(out["p_value"].iloc[0]), 0.05)
        self.assertEqual(int(out["n_a"].iloc[0]), 2)

    def test_mode_variant_compares_modes(self):
        rng = np.random.default_rng(3)
        df = pd.DataFrame(
            {
                "name": ["f"] * 120,
                "mode": ["latency"] * 60 + ["throughput"] * 60,
                "cycles": np.r_[
                    rng.normal(100, 5, 60),
                    rng.normal(80, 5, 60),
                ],
            }
        )
        out = compare(df, event=["cycles"], variant="mode")
        self.assertEqual(out["baseline"].tolist(), ["latency"])
        self.assertEqual(out["challenger"].tolist(), ["throughput"])

    def test_named_index_is_reset(self):
        rng = np.random.default_rng(4)
        df = pd.DataFrame(
            {
                "name": ["a"] * 40 + ["b"] * 40,
                "cycles": rng.normal(100, 5, 80),
            }
        ).set_index("name")
        out = compare(df, event=["cycles"])
        self.assertEqual(out["baseline"].tolist(), ["a"])

    def test_file_variant_grouped_by_data_and_mode(self):
        out = compare(_file_df(), event=["cycles"], baseline="base", variant="file")
        by_challenger = {r["challenger"]: r for _, r in out.iterrows()}
        self.assertNotIn("name", out.columns)
        self.assertFalse(by_challenger["same"]["significant"])
        self.assertTrue(by_challenger["fast"]["significant"])

    def test_file_variant_unrelated_names_are_compared(self):
        df = _file_df()
        df = df.copy()
        df.loc[df["file"] == "fast", "name"] = "other"
        out = compare(df, event=["cycles"], baseline="base", variant="file")
        self.assertEqual(sorted(out["challenger"].unique().tolist()), ["fast", "same"])

    def test_data_values_are_grouped_and_shown(self):
        rng = np.random.default_rng(41)
        df = pd.DataFrame(
            {
                "file": ["a.out@hash"] * 200,
                "name": ["base"] * 100 + ["fast"] * 100,
                "mode": ["latency"] * 200,
                "data.rsi": ([1] * 50 + [2] * 50) * 2,
                "samples": list(range(50)) * 4,
                "cycles": np.concatenate(
                    [
                        rng.normal(100.0, 5.0, 50),
                        rng.normal(200.0, 5.0, 50),
                        rng.normal(80.0, 5.0, 50),
                        rng.normal(160.0, 5.0, 50),
                    ]
                ),
            }
        )
        out = compare(df, event=["cycles"], baseline="base")
        self.assertIn("data.rsi", out.columns)
        self.assertEqual(sorted(out["data.rsi"].tolist()), [1, 2])
        self.assertEqual(out["baseline"].unique().tolist(), ["base"])
        self.assertEqual(out["challenger"].unique().tolist(), ["fast"])
        self.assertEqual(len(out), 2)

    def test_constant_data_column_is_shown(self):
        df = _df()
        df = df.copy()
        df["data.rsi"] = 64
        out = compare(df, event=["cycles"], baseline="base")
        self.assertIn("data.rsi", out.columns)
        self.assertEqual(out["data.rsi"].unique().tolist(), [64])

    def test_config_values_are_grouped_and_shown(self):
        rng = np.random.default_rng(42)
        df = pd.DataFrame(
            {
                "file": ["a.out@hash"] * 200,
                "name": ["base"] * 100 + ["fast"] * 100,
                "mode": ["latency"] * 200,
                "config.dcache": (["hot"] * 50 + ["cold"] * 50) * 2,
                "samples": list(range(50)) * 4,
                "cycles": np.concatenate(
                    [
                        rng.normal(100.0, 5.0, 50),
                        rng.normal(200.0, 5.0, 50),
                        rng.normal(80.0, 5.0, 50),
                        rng.normal(160.0, 5.0, 50),
                    ]
                ),
            }
        )
        out = compare(df, event=["cycles"], baseline="base")
        self.assertIn("config.dcache", out.columns)
        self.assertEqual(sorted(out["config.dcache"].tolist()), ["cold", "hot"])
        self.assertEqual(out["baseline"].unique().tolist(), ["base"])
        self.assertEqual(out["challenger"].unique().tolist(), ["fast"])
        self.assertEqual(len(out), 2)

    def test_mismatched_config_is_not_compared(self):
        rng = np.random.default_rng(43)
        df = pd.DataFrame(
            {
                "file": ["a.out@hash"] * 80,
                "name": ["base"] * 40 + ["fast"] * 40,
                "mode": ["latency"] * 80,
                "config.dcache": ["hot"] * 40 + ["cold"] * 40,
                "samples": list(range(40)) * 2,
                "cycles": np.concatenate(
                    [rng.normal(100.0, 5.0, 40), rng.normal(80.0, 5.0, 40)]
                ),
            }
        )
        out = compare(df, event=["cycles"], baseline="base")
        self.assertEqual(out["challenger"].unique().tolist(), [""])
        self.assertTrue(out["p_value"].isna().all())
        self.assertFalse(out["significant"].any())

    def test_file_variant_unrelated_modes_never_compared(self):
        df = _file_df()
        df = df.copy()
        df.loc[df["file"] == "fast", "mode"] = "throughput"
        out = compare(df, event=["cycles"], baseline="base", variant="file")
        compared = out[out["challenger"] != ""]
        self.assertEqual(compared["challenger"].unique().tolist(), ["same"])
        self.assertEqual(compared["mode"].unique().tolist(), ["latency"])
        lone = out[out["baseline"] == "fast"]
        self.assertEqual(lone["challenger"].unique().tolist(), [""])
        self.assertTrue(lone["p_value"].isna().all())

    def test_per_mode_partitioning(self):
        rng = np.random.default_rng(9)
        df = pd.DataFrame(
            {
                "file": ["a.out@hash"] * 200,
                "name": ["a"] * 50 + ["b"] * 50 + ["a"] * 50 + ["b"] * 50,
                "mode": ["latency"] * 100 + ["throughput"] * 100,
                "samples": list(range(50)) * 4,
                "cycles": np.concatenate(
                    [
                        rng.normal(100.0, 5.0, 50),
                        rng.normal(100.0, 5.0, 50),
                        rng.normal(100.0, 5.0, 50),
                        rng.normal(200.0, 5.0, 50),
                    ]
                ),
            }
        )
        out = compare(df, event=["cycles"], baseline="a")
        by_mode = {r["mode"]: r for _, r in out.iterrows()}
        self.assertEqual(sorted(by_mode), ["latency", "throughput"])
        self.assertFalse(by_mode["latency"]["significant"])
        self.assertTrue(by_mode["throughput"]["significant"])

    def test_no_cooccurring_baseline_compares_what_it_can(self):
        df = _df()
        df = df.copy()
        df.loc[df["name"] != "base", "mode"] = "throughput"
        out = compare(df, event=["cycles"], baseline="base")
        compared = out[out["challenger"] != ""]
        self.assertEqual(compared["mode"].unique().tolist(), ["throughput"])
        self.assertEqual(compared["baseline"].unique().tolist(), ["fast"])
        self.assertEqual(compared["challenger"].unique().tolist(), ["same"])
        lone = out[out["challenger"] == ""]
        self.assertEqual(lone["baseline"].unique().tolist(), ["base"])
        self.assertEqual(lone["mode"].unique().tolist(), ["latency"])
        self.assertTrue(lone["p_value"].isna().all())

    def test_unknown_event_raises(self):
        with self.assertRaises(ValueError):
            compare(_df(), event=["nope"])

    def test_alpha_validation(self):
        with self.assertRaises(ValueError):
            compare(_df(), event=["cycles"], alpha=0.0)

    def test_missing_mode_matches_every_mode(self):
        rng = np.random.default_rng(31)
        df = pd.DataFrame(
            {
                "file": ["a.out@hash"] * 200,
                "name": ["bench"] * 100 + ["track"] * 100,
                "mode": ["latency"] * 50 + ["throughput"] * 50 + [None] * 100,
                "samples": list(range(50)) * 2 + list(range(100)),
                "cycles": rng.normal(100.0, 5.0, 200),
            }
        )
        out = compare(df, event=["cycles"], baseline="bench")
        compared = out[out["challenger"] != ""]
        self.assertEqual(
            sorted(compared["mode"].unique().tolist()), ["latency", "throughput"]
        )
        self.assertEqual(compared["baseline"].unique().tolist(), ["bench"])
        self.assertEqual(compared["challenger"].unique().tolist(), ["track"])
        lone = out[out["challenger"] == ""]
        self.assertEqual(lone["baseline"].unique().tolist(), ["track"])
        self.assertTrue(lone["p_value"].isna().all())

    def test_all_modes_missing_compares_together(self):
        df = _df()
        df = df.copy()
        df["mode"] = None
        out = compare(df, event=["cycles"], baseline="base")
        self.assertEqual(sorted(out["challenger"].unique().tolist()), ["fast", "same"])

    def test_columns(self):
        out = compare(_df(), event=["cycles"])
        self.assertEqual(
            out.columns.tolist(),
            [
                "baseline",
                "challenger",
                "mode",
                "event",
                "ci_low",
                "ci_high",
                "p_value",
                "p_adjusted",
                "alpha",
                "significant",
                "n_a",
                "n_b",
                "n_required",
                "diff",
            ],
        )

    def test_smart_diff(self):
        out = compare(_df(), event=["cycles"], baseline="base")
        shown = cli._format_cmp_table(out)
        for _, r in shown.iterrows():
            if r["challenger"] == "same":
                self.assertEqual(r["diff"], "-")
            else:
                self.assertRegex(str(r["diff"]), r"^[+-]\d+\.\d\d%$")

    def test_significant_matches_adjusted_p_value_vs_alpha(self):
        out = compare(_df(), event=["cycles"], baseline="base")
        for _, r in out.iterrows():
            self.assertEqual(
                bool(r["significant"]),
                bool(float(r["p_adjusted"]) < float(r["alpha"])),
            )
            self.assertAlmostEqual(float(r["alpha"]), 0.05)

    def test_ci_contains_diff_and_is_ordered(self):
        out = compare(_df(), event=["cycles"], baseline="base")
        for _, r in out.iterrows():
            self.assertLessEqual(r["ci_low"], r["diff"])
            self.assertLessEqual(r["diff"], r["ci_high"])

    def test_ci_level_follows_alpha(self):
        rng = np.random.default_rng(0)
        a = rng.normal(100.0, 5.0, 200)
        b = rng.normal(110.0, 5.0, 200)
        wide = clt_test(a, b, alpha=0.05)
        narrow = clt_test(a, b, alpha=0.01)
        self.assertLessEqual(wide["ci_low"], wide["diff"])
        self.assertLessEqual(wide["diff"], wide["ci_high"])
        self.assertLessEqual(narrow["ci_low"], wide["ci_low"])
        self.assertGreaterEqual(narrow["ci_high"], wide["ci_high"])

    def test_incomparable_modes_are_shown(self):
        df = _df()
        df = df.copy()
        df.loc[df["name"] == "fast", "mode"] = "throughput"
        out = compare(df, event=["cycles"], baseline="base")
        compared = out[out["challenger"] != ""]
        self.assertEqual(compared["challenger"].unique().tolist(), ["same"])
        self.assertEqual(compared["mode"].unique().tolist(), ["latency"])
        lone = out[out["baseline"] == "fast"]
        self.assertEqual(lone["challenger"].unique().tolist(), [""])
        self.assertEqual(lone["mode"].unique().tolist(), ["throughput"])
        self.assertTrue(lone["p_value"].isna().all())

    def test_incomparable_empty_event_shows_inconclusive(self):
        df = _df()
        df = df.copy()
        df["cycles"] = float("nan")
        out = compare(df, event=["cycles"], baseline="base")
        self.assertEqual(out["baseline"].unique().tolist(), ["base"])
        self.assertEqual(sorted(out["challenger"].unique().tolist()), ["fast", "same"])
        self.assertTrue(out["p_value"].isna().all())
        self.assertFalse(out["significant"].any())


class TestCompareCmd(unittest.TestCase):
    def test_compare_cmd_exists(self):
        self.assertTrue(callable(cli.main))

    def test_compare_python_and_cli_share_local_config_defaults(self):
        rng = np.random.default_rng(11)
        n = 40
        df = pd.DataFrame(
            {
                "file": ["a"] * n + ["b"] * n,
                "name": "f",
                "mode": "latency",
                "duration_time": np.concatenate(
                    [rng.normal(100.0, 5.0, n), rng.normal(130.0, 5.0, n)]
                ),
                "operations": 2,
            }
        )
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, ".perfconfig").write_text(
                "[compare]\nalpha = 0.01\ncorrection = bh\ngroup-by = [mode]\n"
                "event = [duration_time/operations]\n",
                encoding="utf-8",
            )
            old = os.getcwd()
            os.chdir(tmp)
            self.addCleanup(os.chdir, old)
            args = cli._build_parser().parse_args([])
            self.assertEqual(args.alpha, 0.01)
            self.assertEqual(args.correction, "bh")
            self.assertEqual(args.groupby, "mode")
            out = compare(df)
            self.assertEqual(
                out["event"].unique().tolist(), ["duration_time/operations"]
            )
            self.assertEqual(out["alpha"].unique().tolist(), [0.01])
            explicit = compare(df, alpha=0.02)
            self.assertEqual(explicit["alpha"].unique().tolist(), [0.02])

    def test_compare_accepts_group_by(self):
        from perf.cfg import groupby_default

        parser = cli._build_parser()
        args = parser.parse_args(["-g", "mode,data.*,config.*"])
        self.assertEqual(args.groupby, "mode,data.*,config.*")
        self.assertEqual(
            parser.parse_args([]).groupby, ",".join(groupby_default("compare"))
        )

    def test_compare_accepts_sort_by(self):
        parser = cli._build_parser()
        self.assertEqual(parser.parse_args([]).sort_by, "-diff")
        self.assertEqual(parser.parse_args(["--sort-by=+diff"]).sort_by, "+diff")
        self.assertEqual(
            parser.parse_args(["--sort-by=-p_adjusted"]).sort_by, "-p_adjusted"
        )

    def test_compare_sorts_json_records(self):
        rng = np.random.default_rng(21)
        with tempfile.TemporaryDirectory() as tmp:
            for name, mean in (("a", 100.0), ("b", 80.0), ("c", 120.0)):
                Path(tmp, f"{name}.json").write_text(
                    json.dumps(self._envelope(name, rng.normal(mean, 3, 60).tolist())),
                    encoding="utf-8",
                )
            args = self._args(tmp, json=True, event=["cycles"])
            buf = io.StringIO()
            with patch("sys.stdout", buf):
                cli.main(args)
            records = json.loads(buf.getvalue())
            self.assertEqual([r["challenger"] for r in records], ["c", "b"])
            args.sort_by = "diff"
            buf = io.StringIO()
            with patch("sys.stdout", buf):
                cli.main(args)
            records = json.loads(buf.getvalue())
            self.assertEqual([r["challenger"] for r in records], ["b", "c"])
            args.sort_by = "-diff"
            buf = io.StringIO()
            with patch("sys.stdout", buf):
                cli.main(args)
            records = json.loads(buf.getvalue())
            self.assertEqual([r["challenger"] for r in records], ["c", "b"])

    def test_variant_prefers_names(self):
        self.assertEqual(cli._compare_variant(_df()), "name")
        self.assertEqual(cli._compare_variant(_file_df()), "file")

    def test_csv_duration_values_are_converted_to_ns(self):
        df = cli.table_to_df(
            "file,name,mode,operations,duration_time\n"
            "a.out,func,latency,1,3.00ns\n"
            "a.out,func,latency,1,1.50us\n"
        )
        self.assertEqual(df["duration_time"].tolist(), [3.0, 1500.0])

    def test_load_split_orientation_file(self):
        payload = {
            "file": {"0": "a", "1": "a"},
            "name": {"0": "f", "1": "f"},
            "mode": {"0": "latency", "1": "latency"},
            "cycles": {"0": 1.0, "1": 2.0},
        }
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "data.json").write_text(json.dumps(payload), encoding="utf-8")
            loaded = cli.load(SimpleNamespace(data=[tmp]))
        self.assertEqual(loaded["cycles"].tolist(), [1.0, 2.0])

    def _envelope(self, file_label, values, name="f", mode="latency", operations=1):
        return {
            "file": file_label,
            "name": name,
            "id": "x",
            "time": "2026-01-01 00:00:00",
            "info": {"cpu": {}},
            "output": [
                {"mode": mode, "samples": i, "operations": operations, "cycles": v}
                for i, v in enumerate(values)
            ],
        }

    def _args(self, tmp, **kw):
        base = {
            "data": list(tmp) if isinstance(tmp, (list, tuple)) else [tmp],
            "event": kw.get("event", ["cycles"]),
            "filter": kw.get("filter", None),
            "baseline": kw.get("baseline", None),
            "alpha": kw.get("alpha", 0.05),
            "json": bool(kw.get("json")),
            "interactive": False,
        }
        return SimpleNamespace(**base)

    def test_wildcard_event(self):
        rng = np.random.default_rng(7)
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "a.json").write_text(
                json.dumps(self._envelope("a", rng.normal(100, 5, 50).tolist())),
                encoding="utf-8",
            )
            Path(tmp, "b.json").write_text(
                json.dumps(self._envelope("b", rng.normal(120, 5, 50).tolist())),
                encoding="utf-8",
            )
            buf = io.StringIO()
            with patch("sys.stdout", buf):
                cli.main(self._args(tmp, event=["*"], json=True))
            records = json.loads(buf.getvalue())
        self.assertEqual(records[0]["event"], "cycles")

    def test_baseline_flag(self):
        rng = np.random.default_rng(6)
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "a.json").write_text(
                json.dumps(self._envelope("a", rng.normal(100, 5, 50).tolist())),
                encoding="utf-8",
            )
            Path(tmp, "b.json").write_text(
                json.dumps(self._envelope("b", rng.normal(120, 5, 50).tolist())),
                encoding="utf-8",
            )
            buf = io.StringIO()
            with patch("sys.stdout", buf):
                cli.main(self._args(tmp, baseline="b", json=True))
            records = json.loads(buf.getvalue())
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["baseline"], "b")
        self.assertEqual(records[0]["challenger"], "a")

    def test_named_runs_compared_by_name(self):
        rng = np.random.default_rng(13)
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "base.json").write_text(
                json.dumps(
                    self._envelope(
                        "a.out@hash", rng.normal(100, 5, 60).tolist(), name="base"
                    )
                ),
                encoding="utf-8",
            )
            Path(tmp, "fast.json").write_text(
                json.dumps(
                    self._envelope(
                        "a.out@hash", rng.normal(80, 5, 60).tolist(), name="fast"
                    )
                ),
                encoding="utf-8",
            )
            buf = io.StringIO()
            with patch("sys.stdout", buf):
                cli.main(self._args(tmp, json=True))
            records = json.loads(buf.getvalue())
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["baseline"], "base")
        self.assertEqual(records[0]["challenger"], "fast")
        self.assertTrue(records[0]["significant"])

    def test_json_output(self):
        rng = np.random.default_rng(4)
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "a.json").write_text(
                json.dumps(self._envelope("a", rng.normal(100, 5, 50).tolist())),
                encoding="utf-8",
            )
            Path(tmp, "b.json").write_text(
                json.dumps(self._envelope("b", rng.normal(100, 5, 50).tolist())),
                encoding="utf-8",
            )
            buf = io.StringIO()
            with patch("sys.stdout", buf):
                cli.main(self._args(tmp, json=True))
            records = json.loads(buf.getvalue())
        self.assertEqual(len(records), 1)
        self.assertIn("p_value", records[0])
        self.assertIn("significant", records[0])
        self.assertIn("ci_low", records[0])
        self.assertIn("ci_high", records[0])
        self.assertIn("alpha", records[0])
        self.assertIn("diff", records[0])

    def test_duration_per_op_compared_by_default(self):
        rng = np.random.default_rng(9)
        with tempfile.TemporaryDirectory() as tmp:
            for name, vals in (
                ("a", rng.normal(100, 5, 50)),
                ("b", rng.normal(120, 5, 50)),
            ):
                Path(tmp, f"{name}.json").write_text(
                    json.dumps(
                        {
                            "file": name,
                            "name": "f",
                            "id": "x",
                            "time": "2026-01-01 00:00:00",
                            "info": {"cpu": {}},
                            "output": [
                                {
                                    "mode": "latency",
                                    "samples": i,
                                    "operations": 2,
                                    "duration_time": float(v),
                                }
                                for i, v in enumerate(vals)
                            ],
                        }
                    ),
                    encoding="utf-8",
                )
            buf = io.StringIO()
            with patch("sys.stdout", buf):
                cli.main(self._args(tmp, json=True, event=None))
            records = json.loads(buf.getvalue())
        self.assertEqual(len(records), 1)
        self.assertEqual({r["event"] for r in records}, {"duration_time/operations"})

    def test_totals_are_compared_only_when_asked(self):
        rng = np.random.default_rng(19)
        with tempfile.TemporaryDirectory() as tmp:
            for name, vals in (
                ("a", rng.normal(100, 5, 50)),
                ("b", rng.normal(120, 5, 50)),
            ):
                Path(tmp, f"{name}.json").write_text(
                    json.dumps(self._envelope(name, vals.tolist(), operations=2)),
                    encoding="utf-8",
                )
            buf = io.StringIO()
            with patch("sys.stdout", buf):
                cli.main(self._args(tmp, json=True, event=["cycles"]))
            records = json.loads(buf.getvalue())
        self.assertEqual({r["event"] for r in records}, {"cycles"})

    def test_expression_event(self):
        rng = np.random.default_rng(8)
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "a.json").write_text(
                json.dumps(
                    self._envelope("a", rng.normal(100, 5, 60).tolist(), operations=10)
                ),
                encoding="utf-8",
            )
            Path(tmp, "b.json").write_text(
                json.dumps(
                    self._envelope("b", rng.normal(80, 5, 60).tolist(), operations=10)
                ),
                encoding="utf-8",
            )
            buf = io.StringIO()
            with patch("sys.stdout", buf):
                cli.main(self._args(tmp, event=["cycles/operations"], json=True))
            records = json.loads(buf.getvalue())
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["event"], "cycles/operations")
        self.assertEqual(records[0]["baseline"], "a")
        self.assertEqual(records[0]["challenger"], "b")
        self.assertTrue(records[0]["significant"])

    def test_same_file_label_compared_by_source(self):
        rng = np.random.default_rng(11)
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp, "a.json")
            base.write_text(
                json.dumps(
                    self._envelope("branch@b04f8237", rng.normal(100, 5, 60).tolist())
                ),
                encoding="utf-8",
            )
            Path(tmp, "b.json").write_text(
                json.dumps(
                    self._envelope("branch@b04f8237", rng.normal(120, 5, 60).tolist())
                ),
                encoding="utf-8",
            )
            buf = io.StringIO()
            with patch("sys.stdout", buf):
                cli.main(self._args(tmp, json=True))
            records = json.loads(buf.getvalue())
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["baseline"], "a.json")
        self.assertEqual(records[0]["challenger"], "b.json")

    def test_envelope_config_is_matched(self):
        rng = np.random.default_rng(14)
        with tempfile.TemporaryDirectory() as tmp:
            for name, config, values in (
                ("a", "hot", rng.normal(100, 5, 60).tolist()),
                ("b", "cold", rng.normal(80, 5, 60).tolist()),
            ):
                payload = self._envelope("a.out@hash", values, name="f")
                payload["shared"] = {"config": {"dcache": config}}
                Path(tmp, f"{name}.json").write_text(
                    json.dumps(payload), encoding="utf-8"
                )
            buf = io.StringIO()
            with patch("sys.stdout", buf):
                cli.main(self._args(tmp, json=True))
            records = json.loads(buf.getvalue())
        self.assertEqual(len(records), 2)
        self.assertEqual(sorted(r["config.dcache"] for r in records), ["cold", "hot"])
        self.assertEqual({r["challenger"] for r in records}, {""})
        self.assertFalse(any(r["significant"] for r in records))

    def test_distinct_file_labels_use_file_variant(self):
        rng = np.random.default_rng(12)
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "a.json").write_text(
                json.dumps(
                    self._envelope("branch@aaa", rng.normal(100, 5, 60).tolist())
                ),
                encoding="utf-8",
            )
            Path(tmp, "b.json").write_text(
                json.dumps(
                    self._envelope("branch@bbb", rng.normal(120, 5, 60).tolist())
                ),
                encoding="utf-8",
            )
            buf = io.StringIO()
            with patch("sys.stdout", buf):
                cli.main(self._args(tmp, json=True))
            records = json.loads(buf.getvalue())
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["baseline"], "branch@aaa")
        self.assertEqual(records[0]["challenger"], "branch@bbb")

    def _records_df(self, seed=20):
        rng = np.random.default_rng(seed)
        n = 60
        files = ["perf1.data"] * n + ["perf2.data"] * n
        syms = (["foo"] * 30 + ["bar"] * 30) * 2
        shift = np.array([0.0] * n + [30.0] * n)
        return pd.DataFrame(
            {
                "file": files,
                "sym": syms,
                "cycles": rng.normal(1000.0, 20.0, 2 * n) + shift,
                "instructions": rng.normal(500.0, 10.0, 2 * n),
                "pid": [111] * n + [222] * n,
                "ip": list(range(2 * n)),
            }
        )

    def _write_records(self, tmp):
        paths = []
        for name in ("perf1.data", "perf2.data"):
            path = Path(tmp, name)
            with open(path, "wb") as fh:
                fh.write(b"PERFILE1" + b"\x00" * 64)
            paths.append(str(path))
        return paths

    def test_records_compared_by_data_and_mode(self):
        with tempfile.TemporaryDirectory() as tmp:
            paths = self._write_records(tmp)
            args = self._args(paths, json=True)
            args.event = None
            with patch.object(cli, "parse", return_value=self._records_df()):
                buf = io.StringIO()
                with patch("sys.stdout", buf):
                    cli.main(args)
                records = json.loads(buf.getvalue())
        self.assertNotIn("name", records[0])
        self.assertEqual(len(records), 2)
        self.assertEqual(
            sorted(r["event"] for r in records), ["cycles", "instructions"]
        )
        cycles = [r for r in records if r["event"] == "cycles"]
        self.assertEqual(len(cycles), 1)
        self.assertTrue(cycles[0]["significant"])
        self.assertEqual(cycles[0]["baseline"], "perf1.data")
        self.assertEqual(cycles[0]["challenger"], "perf2.data")

    def test_records_explicit_event(self):
        with tempfile.TemporaryDirectory() as tmp:
            paths = self._write_records(tmp)
            args = self._args(paths, event=["cycles"], json=True)
            with patch.object(cli, "parse", return_value=self._records_df()):
                buf = io.StringIO()
                with patch("sys.stdout", buf):
                    cli.main(args)
                records = json.loads(buf.getvalue())
        self.assertTrue(records)
        self.assertTrue(all(r["event"] == "cycles" for r in records))

    def test_records_found_by_data_glob_in_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            paths = []
            for name in ("run1.data", "run2.data"):
                path = Path(tmp, name)
                with open(path, "wb") as fh:
                    fh.write(b"PERFILE1" + b"\x00" * 64)
                paths.append(str(path))
            args = self._args(tmp, event=["cycles"], json=True)
            with patch.object(cli, "parse", return_value=self._records_df()):
                buf = io.StringIO()
                with patch("sys.stdout", buf):
                    cli.main(args)
                records = json.loads(buf.getvalue())
        self.assertTrue(records)
        self.assertTrue(all(r["event"] == "cycles" for r in records))

    def test_records_require_symbols(self):
        with tempfile.TemporaryDirectory() as tmp:
            paths = self._write_records(tmp)
            df = self._records_df().drop(columns=["sym"])
            args = self._args(paths, json=True)
            args.event = None
            with patch.object(cli, "parse", return_value=df):
                with self.assertRaises(SystemExit):
                    cli.main(args)

    def test_names_compared_across_files(self):
        rng = np.random.default_rng(7)
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "a.json").write_text(
                json.dumps(
                    self._envelope("a", rng.normal(100, 5, 30).tolist(), name="f")
                ),
                encoding="utf-8",
            )
            Path(tmp, "b.json").write_text(
                json.dumps(
                    self._envelope("b", rng.normal(200, 5, 30).tolist(), name="g")
                ),
                encoding="utf-8",
            )
            buf = io.StringIO()
            with patch("sys.stdout", buf):
                cli.main(self._args(tmp, json=True))
            records = json.loads(buf.getvalue())
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["baseline"], "f")
        self.assertEqual(records[0]["challenger"], "g")
        self.assertTrue(records[0]["significant"])

    def test_event_and_filter(self):
        rng = np.random.default_rng(5)
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "a.json").write_text(
                json.dumps(self._envelope("a", rng.normal(100, 5, 30).tolist())),
                encoding="utf-8",
            )
            Path(tmp, "b.json").write_text(
                json.dumps(self._envelope("b", rng.normal(200, 5, 30).tolist())),
                encoding="utf-8",
            )
            buf = io.StringIO()
            with patch("sys.stdout", buf):
                cli.main(
                    self._args(
                        tmp, event=["cycles"], filter='file == "a" or file == "b"'
                    )
                )
            self.assertIn("challenger", buf.getvalue())

    def test_filter(self):
        rng = np.random.default_rng(15)
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "a.json").write_text(
                json.dumps(self._envelope("a", rng.normal(100, 5, 30).tolist())),
                encoding="utf-8",
            )
            Path(tmp, "b.json").write_text(
                json.dumps(self._envelope("b", rng.normal(200, 5, 30).tolist())),
                encoding="utf-8",
            )
            buf = io.StringIO()
            with patch("sys.stdout", buf):
                cli.main(self._args(tmp, filter='mode == "latency"'))
            self.assertIn("challenger", buf.getvalue())


class TestAnalyzeCompare(unittest.TestCase):
    def _analyze_envelope(self, asm, event=None):
        import perf

        df = perf.analyze(
            target={"asm": asm},
            event=event or ["index", "assembly-intel", "encoding", "address", "size"],
        )
        from perf.bench import _record_envelope

        return _record_envelope(df)

    def test_prove_uses_compare_section_explore_defaults(self):
        with tempfile.TemporaryDirectory() as tmp:
            paths = [str(Path(tmp, "a.json")), str(Path(tmp, "b.json"))]
            for path in paths:
                Path(path).write_text(
                    json.dumps(self._analyze_envelope("mov eax, 1")),
                    encoding="utf-8",
                )
            Path(tmp, ".perfconfig").write_text(
                "[compare]\nbackend.explore.steps = 5\n"
                "backend.explore.time_budget = 2.0\n",
                encoding="utf-8",
            )
            old = os.getcwd()
            os.chdir(tmp)
            self.addCleanup(os.chdir, old)
            proven = {"proven": True, "status": "proven"}
            with patch("perf.mca.prove", return_value=proven) as prove:
                cli._prove_analyze_files(paths)
            explore = prove.call_args.kwargs["config"]["backend"]["explore"]
            self.assertEqual(explore["steps"], 5)
            self.assertEqual(explore["time_budget"], 2.0)
            with patch("perf.mca.prove", return_value=proven) as prove:
                cli._prove_analyze_files(paths, explore_config={"steps": 7})
            explore = prove.call_args.kwargs["config"]["backend"]["explore"]
            self.assertEqual(explore["steps"], 7)
            self.assertEqual(explore["time_budget"], 2.0)

    def test_analyze_payload_detection(self):
        payload = self._analyze_envelope("mov eax, 1")
        self.assertTrue(cli._is_analyze_payload(payload))
        self.assertFalse(cli._is_analyze_payload({"output": []}))
        self.assertFalse(
            cli._is_analyze_payload({"output": [{"mode": "latency", "cycles": 1.0}]})
        )

    def test_code_extraction_prefers_encoding(self):
        payload = self._analyze_envelope("mov eax, 1")
        code, asm = cli._code_from_analyze_payload(payload)
        self.assertIsInstance(code, bytes)
        self.assertIn("mov", asm)
        from perf.arch import arch as get_arch

        arch = get_arch()
        self.assertEqual(code, arch.assemble("mov eax, 1", arch._SETUP_BASE))

    def test_code_extraction_uses_assembly_without_encoding(self):
        payload = self._analyze_envelope(
            "mov eax, 1", event=["index", "assembly-intel", "address", "size"]
        )
        code, asm = cli._code_from_analyze_payload(payload)
        self.assertIsInstance(code, str)
        self.assertIn("mov", code)
        self.assertEqual(code, asm)
        with self.assertRaises(SystemExit):
            cli._code_from_analyze_payload({"output": [{"index": 0}]})

    def test_code_extraction_ignores_removed_flow_columns(self):
        payload = {
            "output": [
                {
                    "index": 0,
                    "assembly-intel-flow": "jmp .L1000000",
                    "address": 0x1000000,
                    "size": 5,
                }
            ]
        }
        self.assertFalse(cli._is_analyze_payload(payload))
        with self.assertRaises(SystemExit):
            cli._code_from_analyze_payload(payload)

    def test_code_extraction_uses_plain_assembly_with_depth(self):
        payload = self._analyze_envelope(
            "nop; jmp 0x1000000; ret",
            event=["index", "depth", "assembly-intel", "address", "size"],
        )
        self.assertTrue(cli._is_analyze_payload(payload))
        code, asm = cli._code_from_analyze_payload(payload)
        self.assertIsInstance(code, str)
        self.assertIn("jmp .L1000000", code)
        self.assertEqual(code, asm)

    def test_analyze_payload_file_validation(self):
        with tempfile.TemporaryDirectory() as tmp:
            invalid = Path(tmp, "invalid.json")
            invalid.write_text("{", encoding="utf-8")
            with self.assertRaises(SystemExit):
                cli._analyze_payload_from_path(str(invalid))
            other = Path(tmp, "other.json")
            other.write_text(
                json.dumps({"output": [{"cycles": 1.0}]}), encoding="utf-8"
            )
            self.assertIsNone(cli._analyze_payload_from_path(str(other)))
            with self.assertRaises(SystemExit):
                cli._analyze_payload_from_path(str(Path(tmp, "missing.json")))
            valid = Path(tmp, "valid.json")
            valid.write_text(
                json.dumps(self._analyze_envelope("mov eax, 1")), encoding="utf-8"
            )
            self.assertIsNotNone(cli._analyze_payload_from_path(str(valid)))

    def test_analyze_names_strip_run_id(self):
        self.assertEqual(cli._analyze_names({"name": "f-12345678"}, "a.json"), "f")
        self.assertEqual(cli._analyze_names({"name": ""}, "a.json"), "a.json")
        self.assertEqual(cli._analyze_names({}, "a.json"), "a.json")

    def test_explore_file_config_loader(self):
        self.assertEqual(cli._load_explore_file_config(None), {})
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(SystemExit):
                cli._load_explore_file_config(str(Path(tmp, "missing.json")))
            invalid = Path(tmp, "invalid.json")
            invalid.write_text("{", encoding="utf-8")
            with self.assertRaises(SystemExit):
                cli._load_explore_file_config(str(invalid))
            not_dict = Path(tmp, "not-dict.json")
            not_dict.write_text("[]", encoding="utf-8")
            with self.assertRaises(SystemExit):
                cli._load_explore_file_config(str(not_dict))
            bad_explore = Path(tmp, "bad-explore.json")
            bad_explore.write_text(
                json.dumps({"backend": {"explore": []}}), encoding="utf-8"
            )
            with self.assertRaises(SystemExit):
                cli._load_explore_file_config(str(bad_explore))
            unknown = Path(tmp, "unknown.json")
            unknown.write_text(json.dumps({"other": 1}), encoding="utf-8")
            with self.assertRaises(SystemExit):
                cli._load_explore_file_config(str(unknown))
            valid = Path(tmp, "valid.json")
            valid.write_text(
                json.dumps({"backend": {"explore": {"time_budget": 2}}}),
                encoding="utf-8",
            )
            self.assertEqual(
                cli._load_explore_file_config(str(valid)), {"time_budget": 2}
            )
            legacy = Path(tmp, "legacy.json")
            legacy.write_text(
                json.dumps({"explore": {"time_budget": 2}}), encoding="utf-8"
            )
            with self.assertRaises(SystemExit):
                cli._load_explore_file_config(str(legacy))
            ini = Path(tmp, "compare.perfconfig")
            ini.write_text(
                "[compare]\nalpha = 0.1\nbackend.explore.time_budget = 2\n",
                encoding="utf-8",
            )
            self.assertEqual(
                cli._load_explore_file_config(str(ini)), {"time_budget": 2}
            )
            self.assertEqual(
                cli._load_explore_file_config(
                    json.dumps({"backend": {"explore": {"steps": 3}}})
                ),
                {"steps": 3},
            )

    def test_prove_equivalent_analyze_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name, asm in (
                ("a.json", "mov eax, 1"),
                ("b.json", "mov eax, 1"),
            ):
                Path(tmp, name).write_text(
                    json.dumps(self._analyze_envelope(asm)), encoding="utf-8"
                )
            out, result = cli._prove_analyze_files(
                [str(Path(tmp, "a.json")), str(Path(tmp, "b.json"))]
            )
            self.assertTrue(bool(result))
            self.assertTrue(out.iloc[0]["equivalent"])
            self.assertEqual(out.iloc[0]["status"], "proven")

    def test_prove_different_analyze_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "a.json").write_text(
                json.dumps(self._analyze_envelope("mov eax, 1")), encoding="utf-8"
            )
            Path(tmp, "b.json").write_text(
                json.dumps(self._analyze_envelope("mov eax, 2")), encoding="utf-8"
            )
            out, result = cli._prove_analyze_files(
                [str(Path(tmp, "a.json")), str(Path(tmp, "b.json"))]
            )
            self.assertFalse(bool(result))
            self.assertEqual(out.iloc[0]["status"], "counterexample")
            self.assertEqual(out.iloc[0]["detail"], "rax")

    def test_prove_analyze_baseline_swaps_and_validates(self):
        with tempfile.TemporaryDirectory() as tmp:
            paths = [str(Path(tmp, "a.json")), str(Path(tmp, "b.json"))]
            Path(paths[0]).write_text(
                json.dumps(self._analyze_envelope("mov eax, 1")), encoding="utf-8"
            )
            Path(paths[1]).write_text(
                json.dumps(self._analyze_envelope("mov eax, 1; nop")), encoding="utf-8"
            )
            right = json.loads(Path(paths[1]).read_text(encoding="utf-8"))
            out, _ = cli._prove_analyze_files(
                paths, baseline=cli._analyze_names(right, paths[1])
            )
            row = out.iloc[0]
            self.assertEqual(row["baseline"], cli._analyze_names(right, paths[1]))
            self.assertNotEqual(row["baseline"], row["challenger"])
            self.assertTrue(row["equivalent"])
            with self.assertRaises(SystemExit):
                cli._prove_analyze_files(paths, baseline="missing-name")

    def test_compare_cli_rejects_invalid_explore_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp, "config.json")
            config.write_text(
                json.dumps({"backend": {"explore": {"steps": -1}}}),
                encoding="utf-8",
            )
            args = SimpleNamespace(
                paths=[],
                data=None,
                baseline=None,
                json=True,
                interactive=False,
                config=str(config),
            )
            with self.assertRaises(SystemExit):
                cli.main(args, unknown=[])

    def test_compare_cli_reports_inconclusive(self):
        out = pd.DataFrame(
            [
                {
                    "baseline": "a",
                    "challenger": "b",
                    "event": "prove",
                    "equivalent": False,
                    "proven": False,
                    "status": "inconclusive",
                    "reason": "exploration was incomplete",
                    "detail": "",
                }
            ]
        )
        args = SimpleNamespace(
            paths=["a.json", "b.json"],
            data=None,
            baseline=None,
            json=False,
            interactive=False,
            config=None,
        )
        buf = io.StringIO()
        with (
            patch.object(
                cli,
                "_analyze_payload_from_path",
                return_value={"output": [{"assembly-intel": "nop"}]},
            ),
            patch.object(cli, "_prove_analyze_files", return_value=(out, None)),
            patch("sys.stdout", buf),
        ):
            cli.main(args, unknown=[])
        rendered = buf.getvalue()
        self.assertIn("status", rendered)
        self.assertIn("inconclusive", rendered)
        self.assertIn("reason", rendered)
        self.assertNotIn("not proven", rendered)

    def test_compare_cli_analyze_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "a.json").write_text(
                json.dumps(self._analyze_envelope("mov eax, 1")), encoding="utf-8"
            )
            Path(tmp, "b.json").write_text(
                json.dumps(self._analyze_envelope("mov eax, 1")), encoding="utf-8"
            )
            args = SimpleNamespace(
                paths=[str(Path(tmp, "a.json")), str(Path(tmp, "b.json"))],
                data=None,
                event=None,
                filter=None,
                baseline=None,
                alpha=0.05,
                correction="holm",
                json=True,
                interactive=False,
                config=None,
            )
            buf = io.StringIO()
            with patch("sys.stdout", buf):
                cli.main(args, unknown=[])
            records = json.loads(buf.getvalue())
            self.assertEqual(records[0]["event"], "prove")
            self.assertTrue(records[0]["equivalent"])

    def test_compare_cli_analyze_needs_two_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "a.json").write_text(
                json.dumps(self._analyze_envelope("mov eax, 1")), encoding="utf-8"
            )
            with self.assertRaises(SystemExit):
                cli._prove_analyze_files([str(Path(tmp, "a.json"))])

    def test_explore_config_parsing(self):
        explore, remaining = cli._explore_config_from_unknown(
            ["--config.backend.explore.steps=10", "--unknown"]
        )
        self.assertEqual(explore, {"steps": 10})
        self.assertEqual(remaining, ["--unknown"])
        explore, remaining = cli._explore_config_from_unknown(["--config.other=1"])
        self.assertEqual(explore, {})
        self.assertEqual(remaining, ["--config.other=1"])
        explore, remaining = cli._explore_config_from_unknown(
            ["--config.explore.steps=10"]
        )
        self.assertEqual(explore, {})
        self.assertEqual(remaining, ["--config.explore.steps=10"])


class TestStratifiedHelpers(unittest.TestCase):
    def test_strip_run_id_non_hex_tail(self):
        from perf.cmp import _strip_run_id

        self.assertEqual(_strip_run_id("base-zzzzzzzz"), "base-zzzzzzzz")
        self.assertEqual(_strip_run_id("base-12345678"), "base")
        self.assertEqual(_strip_run_id("base"), "base")

    def test_hashable_data_value(self):

        from perf.cmp import _hashable_data_value

        self.assertEqual(_hashable_data_value([1, 2]), (1, 2))
        self.assertEqual(_hashable_data_value({"b": 2, "a": 1}), (("a", 1), ("b", 2)))
        self.assertEqual(_hashable_data_value(np.array([1, 2])), (1, 2))
        self.assertEqual(_hashable_data_value({1, 2}), "{1, 2}")

    def test_hashable_data_value_missing(self):

        from perf.cmp import _MISSING_SENTINEL, _hashable_data_value

        self.assertEqual(_hashable_data_value(None), _MISSING_SENTINEL)
        self.assertEqual(_hashable_data_value(float("nan")), _MISSING_SENTINEL)

    def test_stratified_groups_empty(self):
        from perf.cmp import _stratified_groups

        df = pd.DataFrame({"data.x": [1, 2], "cycles": [10, 20]})
        self.assertEqual(_stratified_groups(df, df, []), [])
        self.assertEqual(_stratified_groups(df, df, ["missing"]), [])
        single = pd.DataFrame({"data.x": [1, 1], "cycles": [10, 20]})
        self.assertEqual(_stratified_groups(single, single, ["data.x"]), [])
        other = pd.DataFrame({"data.x": [3, 4], "cycles": [10, 20]})
        self.assertEqual(_stratified_groups(df, other, ["data.x"]), [])

    def test_data_columns_exclude(self):
        from perf.cmp import _data_columns

        df = pd.DataFrame({"data.x": [1], "a": [2]})
        self.assertEqual(_data_columns(df), ["data.x"])
        self.assertEqual(_data_columns(df, exclude=["data.x"]), [])


class TestMetricColumnsCache(unittest.TestCase):
    def test_metric_columns_cache(self):
        from perf.cmp import derived_metrics, metric_columns
        from perf.data import _derived_metrics_cached, _metric_columns_cached

        _metric_columns_cached.cache_clear()
        _derived_metrics_cached.cache_clear()
        self.addCleanup(_metric_columns_cached.cache_clear)
        self.addCleanup(_derived_metrics_cached.cache_clear)
        df = pd.DataFrame(
            {
                "cycles": [1.0, 2.0],
                "instructions": [3.0, 4.0],
                "operations": [1, 1],
                "threads": [1, 1],
                "index": [0, 1],
                "name": ["a", "b"],
            }
        )
        first = metric_columns(df)
        second = metric_columns(df)
        self.assertEqual(first, second)
        self.assertIsNot(first, second)
        self.assertNotIn("index", first)
        d1 = derived_metrics(df)
        d2 = derived_metrics(df)
        self.assertEqual(d1, d2)
        self.assertIn("cycles/operations", d1)

    def test_concurrent_metric_columns_are_consistent_and_copy_safe(self):
        from perf.cmp import derived_metrics, metric_columns
        from perf.data import _derived_metrics_cached, _metric_columns_cached

        _metric_columns_cached.cache_clear()
        _derived_metrics_cached.cache_clear()
        self.addCleanup(_metric_columns_cached.cache_clear)
        self.addCleanup(_derived_metrics_cached.cache_clear)
        df = pd.DataFrame(
            {
                "cycles": [1.0, 2.0],
                "instructions": [3.0, 4.0],
                "operations": [1, 1],
                "threads": [1, 1],
                "name": ["a", "b"],
            }
        )
        expected = ["cycles", "instructions"]
        expected_derived = [
            "cycles/operations",
            "instructions/operations",
            "cycles/threads",
            "instructions/threads",
            "cycles/operations/threads",
            "instructions/operations/threads",
            "instructions/cycles",
        ]
        errors = []
        barrier = threading.Barrier(8, timeout=10)

        def worker():
            try:
                barrier.wait(timeout=10)
                for _ in range(100):
                    columns = metric_columns(df)
                    derived = derived_metrics(df)
                    if columns != expected:
                        raise AssertionError(columns)
                    if derived != expected_derived:
                        raise AssertionError(derived)
                    columns.append("mutated")
                    if "mutated" in metric_columns(df):
                        raise AssertionError("cache leaked a mutable list")
            except BaseException as ex:
                errors.append(ex)

        threads = [threading.Thread(target=worker) for _ in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=30)
        self.assertEqual(errors, [])
        self.assertGreaterEqual(_metric_columns_cached.cache_info().currsize, 1)
        self.assertGreaterEqual(_derived_metrics_cached.cache_info().currsize, 1)


class TestWelchTWithInvalidInputs(unittest.TestCase):
    def test_welch_nan_with_zero_se_is_nan_not_significant(self):
        from perf.cmp import _welch_from_stats

        r = _welch_from_stats(float("nan"), 0.0, 5, 1.0, 0.0, 5)
        self.assertTrue(math.isnan(r["p_value"]))
        r2 = _welch_from_stats(0.0, 0.0, 5, 0.0, 0.0, 5)
        self.assertEqual(r2["p_value"], 1.0)
        r3 = _welch_from_stats(0.0, 0.0, 5, 1.0, 0.0, 5)
        self.assertEqual(r3["p_value"], 0.0)
        self.assertEqual(r3["t"], math.inf)

    def test_t_distribution_helpers(self):
        from perf.cmp import _norm_cdf, _t_cdf, _t_two_sided_p, t_critical

        self.assertAlmostEqual(t_critical(0.05, 10), 2.228, places=3)
        self.assertAlmostEqual(t_critical(0.05, 30), 2.042, places=3)
        self.assertAlmostEqual(t_critical(0.05, float("inf")), 1.96, places=2)
        self.assertAlmostEqual(_t_two_sided_p(2.228, 10), 0.05, places=3)
        self.assertAlmostEqual(_t_cdf(0.0, 10), 0.5)
        self.assertAlmostEqual(_t_cdf(1.0e6, 10), 1.0)
        self.assertAlmostEqual(_t_cdf(-1.0e6, 10), 0.0)
        self.assertAlmostEqual(_norm_cdf(0.0), 0.5)
        self.assertTrue(math.isnan(_t_cdf(float("nan"), 10)))
        self.assertTrue(math.isnan(_t_cdf(1.0, 0)))
        self.assertTrue(math.isnan(_t_two_sided_p(1.0, 0)))
        self.assertTrue(math.isfinite(_t_two_sided_p(1.0, float("nan"))))


class TestCompStatGuards(unittest.TestCase):
    def _summary(self, n=30, mean=1.0, std=1.0, se=0.2):
        return {"n": n, "mean": mean, "std": std, "se": se}

    def test_welch_guards_percentage_calculation(self):
        with patch(
            "perf.cmp._summarize",
            side_effect=[self._summary(mean=1.0), self._summary(mean="bad")],
        ):
            r = welch_ttest([1.0], [2.0])
        self.assertTrue(math.isnan(r["diff_pct"]))

        with (
            patch(
                "perf.cmp._summarize",
                side_effect=[self._summary(mean="bad"), self._summary()],
            ),
            patch(
                "perf.cmp._welch_from_stats",
                return_value={
                    "diff": 1.0,
                    "se_diff": 0.0,
                    "t": math.inf,
                    "df": math.inf,
                    "p_value": 0.0,
                    "ci_low": 1.0,
                    "ci_high": 1.0,
                },
            ),
        ):
            r = welch_ttest([1.0], [2.0])
        self.assertTrue(math.isnan(r["diff_pct"]))

    def test_welch_significance_guard(self):
        with (
            patch(
                "perf.cmp._summarize", side_effect=[self._summary(), self._summary()]
            ),
            patch(
                "perf.cmp._welch_from_stats",
                return_value={
                    "diff": 1.0,
                    "se_diff": 0.0,
                    "t": 1.0,
                    "df": 10.0,
                    "p_value": "not-a-number",
                    "ci_low": 0.0,
                    "ci_high": 2.0,
                },
            ),
        ):
            r = welch_ttest([1.0], [2.0], alpha="bad")
        self.assertFalse(r["significant"])

    def test_gmean_nonpositive_at_minimum_sample_size(self):
        r = gmean_welch_ttest(
            np.linspace(1.0, 2.0, 30),
            np.concatenate([np.linspace(1.0, 2.0, 29), [0.0]]),
        )
        self.assertTrue(math.isnan(r["p_value"]))
        self.assertFalse(r["significant"])

    def test_gmean_overflow_and_bad_alpha(self):
        a = np.linspace(1.0, 2.0, 30)
        b = np.linspace(2.0, 3.0, 30)
        with patch("perf.cmp.math.exp", side_effect=OverflowError("boom")):
            r = gmean_welch_ttest(a, b)
        self.assertTrue(math.isnan(r["gmean_a"]))
        self.assertTrue(math.isnan(r["diff_pct"]))
        r = gmean_welch_ttest(a, b, alpha="bad")
        self.assertFalse(r["significant"])

    def test_clt_uses_finite_half_and_falls_back_for_ci(self):
        a = np.linspace(1.0, 2.0, 30)
        b = np.zeros(30)
        with patch("perf.cmp._permutation_p", return_value=float("nan")):
            r = clt_test(a, b)
        self.assertEqual(r["p_value"], r["p_mean"])
        self.assertFalse(math.isnan(r["p_value"]))
        self.assertLessEqual(r["ci_low"], r["ci_high"])

        zeros = clt_test(np.zeros(30), np.ones(30))
        self.assertTrue(math.isnan(zeros["diff"]))
        self.assertFalse(zeros["significant"])

    def test_clt_uses_gmean_when_mean_test_is_missing(self):
        fake_mean = {
            "n_a": 30,
            "n_b": 30,
            "mean_a": float("nan"),
            "mean_b": float("nan"),
            "std_a": float("nan"),
            "std_b": float("nan"),
            "se_a": float("nan"),
            "se_b": float("nan"),
            "diff": float("nan"),
            "diff_pct": float("nan"),
            "se_diff": float("nan"),
            "z": float("nan"),
            "p_value": float("nan"),
            "significant": False,
            "ci_low": float("nan"),
            "ci_high": float("nan"),
        }
        fake_geo = {
            "n_a": 30,
            "n_b": 30,
            "gmean_a": 1.0,
            "gmean_b": 2.0,
            "diff_pct": 100.0,
            "z": 2.0,
            "p_value": 0.01,
            "significant": True,
            "ci_low": 50.0,
            "ci_high": 150.0,
        }
        with (
            patch("perf.cmp.welch_ttest", return_value=fake_mean),
            patch("perf.cmp.gmean_welch_ttest", return_value=fake_geo),
            patch("perf.cmp._permutation_p", return_value=float("nan")),
            patch(
                "perf.cmp._bootstrap_ci",
                return_value=(float("nan"), float("nan")),
            ),
        ):
            r = clt_test([1.0] * 30, [2.0] * 30)
        self.assertEqual(r["p_value"], 0.01)
        self.assertEqual(r["diff"], 100.0)
        self.assertEqual((r["ci_low"], r["ci_high"]), (50.0, 150.0))
        self.assertTrue(r["significant"])

    def test_t_two_sided_p_erfc_overflow(self):
        from perf.cmp import _t_two_sided_p

        with patch("perf.cmp.math.erfc", side_effect=OverflowError("boom")):
            r = _t_two_sided_p(1.0, float("inf"))
        self.assertTrue(math.isnan(r))

    @staticmethod
    def _mean_stats():
        return {
            "n_a": 60,
            "n_b": 60,
            "mean_a": 100.0,
            "mean_b": 101.0,
            "std_a": 2.0,
            "std_b": 2.0,
            "se_a": 0.2,
            "se_b": 0.2,
            "diff": 1.0,
            "diff_pct": 1.0,
            "se_diff": 1.0,
            "z": 1.0,
            "p_value": 0.09,
            "significant": False,
            "ci_low": -1.0,
            "ci_high": 3.0,
        }

    @staticmethod
    def _geo_stats():
        return {
            "n_a": 60,
            "n_b": 60,
            "gmean_a": 100.0,
            "gmean_b": 102.0,
            "diff_pct": 2.0,
            "z": 2.0,
            "p_value": 0.01,
            "significant": True,
            "ci_low": 0.1,
            "ci_high": 5.0,
        }

    def test_clt_guards_unusable_pvalues_and_geo_bounds(self):
        mean = self._mean_stats()
        geo = self._geo_stats()
        geo["p_value"] = "bad"
        geo["diff_pct"] = "bad"
        geo["ci_low"] = None
        geo["ci_high"] = None
        with (
            patch("perf.cmp.welch_ttest", return_value=mean),
            patch("perf.cmp.gmean_welch_ttest", return_value=geo),
            patch("perf.cmp._permutation_p", return_value=float("nan")),
            patch(
                "perf.cmp._bootstrap_ci",
                return_value=(float("nan"), float("nan")),
            ),
        ):
            r = clt_test([1.0] * 30, [2.0] * 30)
        self.assertEqual(r["p_value"], 0.09)
        self.assertEqual(r["diff_pct"], 1.0)
        self.assertLessEqual(r["ci_low"], 0.0)
        self.assertGreaterEqual(r["ci_high"], 0.0)

    def test_clt_mean_fallback_uses_percentage_units(self):
        mean = self._mean_stats()
        mean.update(
            mean_a=200.0,
            mean_b=202.0,
            diff=2.0,
            diff_pct=1.0,
            ci_low=-2.0,
            ci_high=6.0,
        )
        geo = self._geo_stats()
        geo["diff_pct"] = "bad"
        with (
            patch("perf.cmp.welch_ttest", return_value=mean),
            patch("perf.cmp.gmean_welch_ttest", return_value=geo),
            patch("perf.cmp._permutation_p", return_value=float("nan")),
            patch(
                "perf.cmp._bootstrap_ci",
                return_value=(float("nan"), float("nan")),
            ),
        ):
            r = clt_test([1.0] * 30, [2.0] * 30)
        self.assertEqual(r["diff"], 1.0)
        self.assertEqual((r["ci_low"], r["ci_high"]), (-1.0, 3.0))

    def test_clt_clamps_bootstrap_interval_to_point(self):
        a = np.linspace(1.0, 2.0, 30)
        b = np.linspace(2.0, 3.0, 30)
        with patch("perf.cmp._bootstrap_ci", return_value=(5.0, 1.0)):
            r = clt_test(a, b)
        self.assertLessEqual(r["ci_low"], r["diff"])
        self.assertLessEqual(r["diff"], r["ci_high"])

    def test_clt_guards_a_failing_ci_calculation(self):
        mean = self._mean_stats()
        geo = self._geo_stats()
        with (
            patch("perf.cmp.welch_ttest", return_value=mean),
            patch("perf.cmp.gmean_welch_ttest", return_value=geo),
            patch("perf.cmp._permutation_p", return_value=float("nan")),
            patch("perf.cmp._bootstrap_ci", side_effect=ValueError("bad")),
        ):
            r = clt_test([1.0] * 30, [2.0] * 30)
        self.assertEqual((r["ci_low"], r["ci_high"]), (0.1, 5.0))


class TestResampling(unittest.TestCase):
    def test_permutation_exact_small_and_shift(self):
        p = permutation_test([1.0, 2.0, 3.0, 4.0], [10.0, 11.0, 12.0, 13.0])
        self.assertAlmostEqual(p, 2.0 / 70.0)
        self.assertGreater(permutation_test([1.0, 2.0, 3.0], [10.0, 11.0, 12.0]), 0.05)

    def test_permutation_same_empty_and_random_path(self):
        self.assertEqual(permutation_test([1.0, 2.0, 3.0], [1.0, 2.0, 3.0]), 1.0)
        self.assertTrue(math.isnan(permutation_test([], [])))
        p = permutation_test(np.arange(30.0), np.arange(30.0) + 10.0, permutations=300)
        self.assertLess(p, 0.05)

    def test_bootstrap_ci_shift_and_determinism(self):
        rng = np.random.default_rng(21)
        a = rng.normal(100.0, 5.0, 100)
        b = rng.normal(80.0, 5.0, 100)
        first = bootstrap_ci(a, b)
        second = bootstrap_ci(a, b)
        self.assertEqual(first, second)
        low, high = first
        self.assertLess(high, 0.0)
        self.assertLess(low, high)
        low, high = gmean_bootstrap_ci(a, b)
        self.assertLess(high, 0.0)

    def test_bootstrap_ci_edges(self):
        self.assertTrue(math.isnan(bootstrap_ci([1.0], [2.0])[0]))
        self.assertTrue(math.isnan(gmean_bootstrap_ci([0.0, 1.0], [1.0, 2.0])[0]))
        self.assertTrue(math.isnan(bootstrap_ci([0.0, 0.0], [1.0, 2.0])[0]))

    def test_bootstrap_ci_bca_fallback(self):
        from perf.cmp import _bootstrap_ci

        rng = np.random.default_rng(22)
        a = rng.normal(100.0, 5.0, 50)
        b = rng.normal(90.0, 5.0, 50)
        with patch("perf.cmp._ndtri", side_effect=ValueError("boom")):
            low, high = _bootstrap_ci(a, b, resamples=200)
        self.assertTrue(math.isfinite(low) and math.isfinite(high))
        self.assertLess(low, high)

    def test_bootstrap_ci_log_jackknife_matches_point_estimate(self):
        from perf.cmp import _jackknife

        xa = np.array([2.0, 3.0, 4.5, 6.0, 8.0])
        xb = np.array([2.5, 3.6, 4.2, 7.0, 9.5])
        la, lb = np.log(xa), np.log(xb)
        expected = np.concatenate(
            [
                lb.mean() - (la.sum() - la) / (la.size - 1),
                (lb.sum() - lb) / (lb.size - 1) - la.mean(),
            ]
        )
        jack = _jackknife(xa, xb, log=True)
        self.assertTrue(np.allclose(jack, expected))
        self.assertAlmostEqual(
            float(jack.mean()), float(lb.mean() - la.mean()), places=12
        )

    def test_required_n_and_power(self):
        from perf.cmp import _required_n_from_stats

        self.assertEqual(_required_n_from_stats(1.0, 1.0, 1.0), 16)
        self.assertEqual(_required_n_from_stats(1.0, 1.0, 0.5), 63)
        self.assertEqual(_required_n_from_stats(1.0, 1.0, 1.0e9), 4)
        self.assertTrue(math.isnan(_required_n_from_stats(1.0, 1.0, 0.0)))
        self.assertTrue(math.isnan(_required_n_from_stats("x", 1.0, 1.0)))
        self.assertTrue(math.isnan(_required_n_from_stats(1.0, 1.0, 1.0, power="x")))

    def test_adjust_pvalues(self):
        from perf.cmp import _adjust_pvalues

        self.assertEqual(
            _adjust_pvalues([0.01, 0.04, 0.03], "holm"), [0.03, 0.06, 0.06]
        )
        self.assertEqual(_adjust_pvalues([0.01, 0.04, 0.03], "bh"), [0.03, 0.04, 0.04])
        self.assertEqual(_adjust_pvalues([0.01, 0.04], "none"), [0.01, 0.04])
        adjusted = _adjust_pvalues([float("nan"), 0.2], "holm")
        self.assertTrue(math.isnan(adjusted[0]))
        self.assertEqual(adjusted[1], 0.2)
        self.assertEqual(_adjust_pvalues([0.1], "unknown"), [0.1])

    def test_compare_correction_modes(self):
        out = compare(_df(), event=["cycles"], baseline="base", correction="none")
        self.assertTrue((out["p_adjusted"] == out["p_value"]).all())
        out = compare(_df(), event=["cycles"], baseline="base", correction="bh")
        self.assertEqual(out.attrs["correction"], "bh")
        with self.assertRaises(ValueError):
            compare(_df(), event=["cycles"], correction="bogus")

    def test_compare_reports_sample_requirements(self):
        out = compare(_df(), event=["cycles"], baseline="base")
        self.assertTrue((out["n_a"] > 0).all())
        self.assertTrue((out["n_b"] > 0).all())
        self.assertTrue(out["n_required"].notna().all())


class TestCompMetricCaching(unittest.TestCase):
    def test_metric_columns_skips_non_numeric_errors(self):
        from perf.cmp import metric_columns

        df = pd.DataFrame({"unique_bad_column": [1, 2]})
        with patch(
            "pandas.api.types.is_numeric_dtype", side_effect=RuntimeError("boom")
        ):
            self.assertEqual(metric_columns(df), [])

    def test_derived_metrics_type_probe_failure(self):
        from perf.cmp import derived_metrics

        df = pd.DataFrame({"unique_derived_column": [1, 2]})
        with patch(
            "pandas.api.types.is_numeric_dtype", side_effect=RuntimeError("boom")
        ):
            self.assertEqual(derived_metrics(df), [])

    def test_metric_cache_is_unlimited(self):
        from perf.cmp import metric_columns
        from perf.data import _metric_columns_cached

        _metric_columns_cached.cache_clear()
        self.addCleanup(_metric_columns_cached.cache_clear)
        total = 300
        for i in range(total):
            metric_columns(pd.DataFrame({f"cycles_{i}": [1.0, 2.0]}))
        self.assertEqual(_metric_columns_cached.cache_info().currsize, total)


class TestCompareFallbackAndSelectorBranches(unittest.TestCase):
    def _df(self):
        return _df()

    def test_compare_filter_restricts_variants(self):
        out = compare(_df(), event=["cycles"], filter='name != "fast"')
        self.assertEqual(out["challenger"].unique().tolist(), ["same"])

    def test_compare_with_sym_and_no_event_uses_metrics(self):
        df = _df()
        df["sym"] = "f"
        out = compare(df, groupby="name")
        self.assertEqual(sorted(out["event"].unique().tolist()), ["cycles"])

    def test_compare_accepts_sym_only_profile_frames(self):
        rng = np.random.default_rng(81)
        df = pd.DataFrame(
            {
                "sym": ["a"] * 40 + ["b"] * 40,
                "ip": [0x1000] * 80,
                "event": ["cycles"] * 80,
                "period": rng.normal(100.0, 5.0, 80),
            }
        )
        out = compare(df, event=["period"])
        self.assertEqual(out["baseline"].unique().tolist(), ["a"])
        self.assertEqual(out["challenger"].unique().tolist(), ["b"])

    def test_compare_honours_a_single_level_index_named_in_groupby(self):
        rng = np.random.default_rng(82)
        df = pd.DataFrame(
            {
                "pid": ([1] * 40 + [1] * 40 + [2] * 40 + [2] * 40),
                "name": (["base"] * 40 + ["fast"] * 40) * 2,
                "cycles": rng.normal(100.0, 5.0, 160),
            }
        ).set_index("pid")
        out = compare(df, event=["cycles"], groupby="pid")
        self.assertEqual(sorted(out["pid"].unique().tolist()), ["1", "2"])

    def test_compare_duplicate_events_are_compared_once(self):
        df = _df()
        df = df[df["name"].isin(["base", "fast"])]
        out = compare(df, event=["cycles", "cycles"])
        self.assertEqual(out["event"].unique().tolist(), ["cycles"])
        self.assertEqual(len(out), 1)

    def test_compare_event_split_failure_falls_back(self):
        with patch("perf.cmp._split_list", side_effect=TypeError("boom")):
            out = compare(_df(), event="cycles")
        self.assertGreater(len(out), 0)

    def test_compare_rejects_only_ignored_events(self):
        with self.assertRaises(ValueError) as ctx:
            compare(_df(), event=["iterations"])
        self.assertIn("no metric columns", str(ctx.exception))

    def test_compare_without_group_keys_compares_all(self):
        out = compare(_df(), event=["cycles"], groupby="")
        self.assertGreater(len(out), 0)
        self.assertEqual(out["baseline"].unique().tolist(), ["base"])

    def test_compare_file_variant_with_all_missing_modes(self):
        df = _df()
        df["file"] = ["base"] * 100 + ["same"] * 100 + ["fast"] * 100
        df["name"] = "f"
        df["mode"] = None
        out = compare(
            df, event=["cycles"], baseline="base", variant="file", groupby="name"
        )
        self.assertEqual(sorted(out["challenger"].unique().tolist()), ["fast", "same"])
        self.assertEqual(out["mode"].unique().tolist(), [""])

    def test_compare_pools_data_when_data_is_not_a_group_key(self):
        rng = np.random.default_rng(77)
        df = pd.DataFrame(
            {
                "name": ["base"] * 80 + ["fast"] * 80,
                "data.rsi": ([1] * 40 + [2] * 40) * 2,
                "samples": list(range(40)) * 4,
                "cycles": rng.normal(100.0, 5.0, 160),
            }
        )
        out = compare(df, event=["cycles"], baseline="base", groupby="name")
        self.assertNotIn("data.rsi", out.columns)
        self.assertEqual(len(out), 1)
        self.assertEqual(out["baseline"].unique().tolist(), ["base"])
        self.assertEqual(out["challenger"].unique().tolist(), ["fast"])
        self.assertEqual(out["n_a"].tolist(), [80])
        self.assertEqual(out["n_b"].tolist(), [80])

    def test_compare_strata_failure_keeps_global_rows(self):
        rng = np.random.default_rng(78)
        df = pd.DataFrame(
            {
                "name": ["base"] * 40 + ["fast"] * 40,
                "data.rsi": ([1] * 20 + [2] * 20) * 2,
                "cycles": rng.normal(100.0, 5.0, 80),
            }
        )
        with patch("perf.cmp._stratified_groups", side_effect=RuntimeError("boom")):
            out = compare(df, event=["cycles"], baseline="base", groupby="name")
        self.assertEqual(len(out), 1)
        self.assertNotIn("data.rsi", out.columns)

    def test_compare_clt_failure_shows_inconclusive(self):
        df = pd.DataFrame(
            {
                "name": ["base"] * 40 + ["fast"] * 40,
                "cycles": np.linspace(100.0, 200.0, 80),
            }
        )
        with patch("perf.cmp.clt_test", side_effect=RuntimeError("boom")):
            out = compare(df, event=["cycles"], baseline="base")
        self.assertEqual(out["baseline"].unique().tolist(), ["base"])
        self.assertEqual(out["challenger"].unique().tolist(), ["fast"])
        self.assertTrue(out["p_value"].isna().all())
        self.assertFalse(out["significant"].any())

    def test_compare_nonfinite_pvalue_shows_inconclusive(self):
        df = pd.DataFrame(
            {
                "name": ["base"] * 40 + ["fast"] * 40,
                "cycles": np.linspace(100.0, 200.0, 80),
            }
        )
        bad = {
            "ci_low": float("nan"),
            "ci_high": float("nan"),
            "p_value": float("nan"),
            "significant": False,
            "diff": float("nan"),
        }
        with patch("perf.cmp.clt_test", return_value=bad):
            out = compare(df, event=["cycles"], baseline="base")
        self.assertEqual(out["challenger"].unique().tolist(), ["fast"])
        self.assertTrue(out["p_value"].isna().all())
        self.assertFalse(out["significant"].any())

    def test_compare_strata_column_probe_failure_is_ignored(self):
        with patch("perf.cmp._data_columns", side_effect=RuntimeError("boom")):
            out = compare(_df(), event=["cycles"], groupby="mode")
        self.assertGreater(len(out), 0)

    def test_group_frames_copy_failure_returns_single_frame(self):
        from perf.cmp import _group_frames

        df = pd.DataFrame({"name": ["a", "b"], "cycles": [1.0, 2.0]})
        with patch.object(pd.DataFrame, "copy", side_effect=RuntimeError("boom")):
            frames = _group_frames(df, ["name"])
        self.assertEqual(len(frames), 1)
        self.assertIs(frames[0], df)

    def test_detect_variant_when_nunique_probes_fail(self):
        from perf.cmp import _detect_variant

        df = pd.DataFrame(
            {"name": ["a", "b"], "file": ["f1", "f2"], "cycles": [1.0, 2.0]}
        )
        with patch("pandas.Series.nunique", side_effect=RuntimeError("boom")):
            self.assertEqual(_detect_variant(df), "name")

    def test_per_operation_prefers_fully_threaded_derived_metric(self):
        from perf.cmp import _per_operation

        df = pd.DataFrame(
            {
                "cycles": [1.0, 2.0],
                "operations": [1, 1],
                "threads": [2, 2],
            }
        )
        self.assertEqual(_per_operation(df), ["cycles/operations/threads"])
        no_ops = pd.DataFrame({"cycles": [1.0, 2.0], "threads": [2, 2]})
        self.assertEqual(_per_operation(no_ops), ["cycles/threads"])
        self.assertIsNone(_per_operation(pd.DataFrame({"name": ["a", "b"]})))

    def test_eval_events_variants(self):
        from perf.cmp import _eval_events

        df = pd.DataFrame({"cycles": [1.0, 2.0], "operations": [1, 1]})
        out, events = _eval_events(df, None)
        self.assertIn("cycles", events)
        self.assertIn("cycles/operations", events)
        self.assertIn("cycles/operations", out.columns)
        self.assertEqual(out["cycles/operations"].tolist(), [1.0, 2.0])

        out, events = _eval_events(df, ["cycles"])
        self.assertEqual(events, ["cycles"])
        self.assertEqual(out["cycles"].tolist(), [1.0, 2.0])

        out, events = _eval_events(df, ["missing +"])
        self.assertEqual(events, [])

        out, events = _eval_events(df, ["cycles / operations"])
        self.assertEqual(events, ["cycles / operations"])
        self.assertEqual(out[events[0]].tolist(), [1.0, 2.0])

        with patch("perf.cmp.quote_columns", side_effect=RuntimeError("boom")):
            out, events = _eval_events(df, ["cycles"])
        self.assertEqual(events, ["cycles"])

    def test_eval_events_copy_failure_is_tolerated(self):
        from perf.cmp import _eval_events

        df = pd.DataFrame({"cycles": [1.0, 2.0]})
        with patch.object(pd.DataFrame, "copy", side_effect=RuntimeError("boom")):
            out, events = _eval_events(df, ["cycles"])
        self.assertEqual(events, ["cycles"])
        self.assertEqual(out["cycles"].tolist(), [1.0, 2.0])


class TestCompHashableAndStrata(unittest.TestCase):
    def test_hashable_data_value_fallbacks(self):
        from perf.cmp import _hashable_data_value

        class BadList(list):
            def __iter__(self):
                raise RuntimeError("boom")

        class BadDict(dict):
            def items(self):
                raise RuntimeError("boom")

        class BadArray(np.ndarray):
            def tolist(self):
                raise RuntimeError("boom")

        class BadHash:
            def __hash__(self):
                raise RuntimeError("boom")

        self.assertEqual(_hashable_data_value(BadList([1, 2])), "[1, 2]")
        self.assertEqual(_hashable_data_value(BadDict(a=1)), "{'a': 1}")
        bad_array = np.array([1, 2]).view(BadArray)
        self.assertEqual(_hashable_data_value(bad_array), str(bad_array))
        bad_hash = BadHash()
        self.assertEqual(_hashable_data_value(bad_hash), str(bad_hash))
        with patch("perf.cmp.pd.isna", side_effect=RuntimeError("boom")):
            self.assertEqual(_hashable_data_value(3), 3)

    def test_stratified_groups_matches_common_values(self):
        from perf.cmp import _stratified_groups

        base = pd.DataFrame(
            {
                "data.rsi": [1] * 35 + [2] * 31,
                "cycles": np.arange(66, dtype=float),
            }
        )
        frame = pd.DataFrame(
            {
                "data.rsi": [1] * 31 + [2] * 35,
                "cycles": np.arange(66, 132, dtype=float),
            }
        )
        out = _stratified_groups(base, frame, ["data.rsi"])
        self.assertEqual([vals["data.rsi"] for vals, _, _ in out], [1, 2])
        for _, b_sub, f_sub in out:
            self.assertGreaterEqual(len(b_sub), 30)
            self.assertGreaterEqual(len(f_sub), 30)

    def test_stratified_groups_skips_under_minimum(self):
        from perf.cmp import _stratified_groups

        base = pd.DataFrame({"data.rsi": [1] * 30, "cycles": np.arange(30.0)})
        frame = pd.DataFrame({"data.rsi": [1] * 29, "cycles": np.arange(29.0)})
        self.assertEqual(_stratified_groups(base, frame, ["data.rsi"]), [])

    def test_stratified_groups_tolerates_bad_columns_and_empty_frames(self):
        from perf.cmp import _stratified_groups

        class BadFrame:
            @property
            def columns(self):
                raise TypeError("columns")

        base = pd.DataFrame({"data.rsi": [1] * 30, "cycles": np.arange(30.0)})
        self.assertEqual(_stratified_groups(BadFrame(), base, ["data.rsi"]), [])
        empty = pd.DataFrame({"data.rsi": [], "cycles": []})
        self.assertEqual(_stratified_groups(empty, empty, ["data.rsi"]), [])
        left = pd.DataFrame({"data.rsi": [1] * 30, "cycles": np.arange(30.0)})
        right = pd.DataFrame({"data.rsi": [2] * 30, "cycles": np.arange(30.0)})
        self.assertEqual(_stratified_groups(left, right, ["data.rsi"]), [])

    def test_stratified_groups_sorts_mixed_hashable_keys(self):
        from perf.cmp import _stratified_groups

        values = [1] * 30 + ["a"] * 30
        base = pd.DataFrame({"data.rsi": values, "cycles": np.arange(60.0)})
        frame = pd.DataFrame({"data.rsi": values, "cycles": np.arange(60.0)})
        out = _stratified_groups(base, frame, ["data.rsi"])
        self.assertEqual(len(out), 2)

    def test_per_operation_tolerates_derived_metric_and_thread_failures(self):
        from perf.cmp import _per_operation

        df = pd.DataFrame({"cycles": [1.0], "operations": [1], "threads": [2]})
        with patch("perf.cmp.derived_metrics", side_effect=RuntimeError("boom")):
            self.assertIsNone(_per_operation(df))
        with patch("perf.cmp.pd.to_numeric", side_effect=RuntimeError("boom")):
            self.assertEqual(_per_operation(df), ["cycles/operations"])

    def test_eval_events_tolerates_non_iterable_events_and_metric_failures(self):
        from perf.cmp import _eval_events

        df = pd.DataFrame({"cycles": [1.0]})
        _out, events = _eval_events(df, 42)
        self.assertEqual(events, [42])
        with patch(
            "perf.cmp.metric_columns", side_effect=[RuntimeError("boom"), ["cycles"]]
        ):
            _out, events = _eval_events(df, None)
        self.assertEqual(events, ["cycles"])

    def test_detect_variant_handles_source_and_nested_failures(self):
        from perf.cmp import _detect_variant

        df = pd.DataFrame(
            {"name": ["a", "b"], "file": ["f", "f"], "source": ["s", "s"]}
        )
        with patch("pandas.Series.nunique", side_effect=RuntimeError("boom")):
            self.assertEqual(_detect_variant(df), "name")
        with patch("pandas.Series.fillna", side_effect=RuntimeError("boom")):
            self.assertEqual(_detect_variant(df), "name")

    def test_welch_handles_bad_summary_values(self):

        bad = {
            "n": 1,
            "mean": object(),
            "std": 1.0,
            "se": 1.0,
        }
        with patch("perf.cmp._summarize", return_value=bad):
            out = welch_ttest([1.0], [2.0])
        self.assertTrue(math.isnan(out["diff_pct"]))


def _frame(names=("a", "b"), modes=("latency",), rows=35):
    records = []
    for name in names:
        for mode in modes:
            for i in range(rows):
                records.append(
                    {
                        "name": name,
                        "mode": mode,
                        "file": name,
                        "cycles": float(10 + i % 3 + (1 if name == "b" else 0)),
                        "operations": 1,
                        "data.rdi": i % 2,
                    }
                )
    return pd.DataFrame(records)


class TestCompareAutoEvents(unittest.TestCase):
    def _df(self):
        rng = np.random.default_rng(3)
        n = 30
        return pd.DataFrame(
            {
                "name": ["base"] * n + ["fast"] * n,
                "mode": ["latency"] * (2 * n),
                "operations": [1] * (2 * n),
                "cycles": np.concatenate([rng.normal(100, 2, n), rng.normal(90, 2, n)]),
                "instructions": np.concatenate(
                    [rng.normal(200, 2, n), rng.normal(190, 2, n)]
                ),
            }
        )

    def test_compare_expands_auto_event_specs(self):
        out = compare(self._df(), event=["auto/operations"], baseline="base")
        self.assertEqual(
            sorted(out["event"].unique().tolist()),
            ["cycles/operations", "instructions/operations"],
        )

    def test_eval_events_expands_auto(self):
        from perf.cmp import _eval_events

        out, events = _eval_events(self._df(), ["auto/operations"])
        self.assertEqual(
            sorted(events), ["cycles/operations", "instructions/operations"]
        )
        self.assertIn("cycles/operations", out.columns)

    def test_configured_events_expand_and_validate(self):
        from perf.cmp import _configured_events

        df = self._df()
        with patch("perf.cmp._cfg.perfconfig_list", return_value=["auto/operations"]):
            self.assertEqual(
                _configured_events(df),
                ["cycles/operations", "instructions/operations"],
            )
        with patch("perf.cmp._cfg.perfconfig_list", return_value=["cycles/operations"]):
            self.assertEqual(_configured_events(df), ["cycles/operations"])
        with patch("perf.cmp._cfg.perfconfig_list", return_value=["cycles/missing"]):
            self.assertIsNone(_configured_events(df))
        with patch("perf.cmp._cfg.perfconfig_list", return_value=["cycles"]):
            self.assertEqual(_configured_events(df), ["cycles"])
        with patch("perf.cmp._cfg.perfconfig_list", return_value=[]):
            self.assertIsNone(_configured_events(df))
        with (
            patch("perf.cmp._cfg.perfconfig_list", return_value=["cycles"]),
            patch("perf.cmp.expand_auto", side_effect=RuntimeError("boom")),
        ):
            self.assertEqual(_configured_events(df), ["cycles"])

    def test_configured_events_accept_hyphenated_refs(self):
        from perf.cmp import _configured_events

        df = self._df()
        with patch(
            "perf.cmp._cfg.perfconfig_list", return_value=["cycles-instructions"]
        ):
            self.assertEqual(_configured_events(df), ["cycles-instructions"])
        hyphenated = df.assign(**{"LLC-loads": [1.0] * len(df)})
        with patch("perf.cmp._cfg.perfconfig_list", return_value=["LLC-loads"]):
            self.assertEqual(_configured_events(hyphenated), ["LLC-loads"])

    def test_compare_without_config_uses_per_operation_events(self):
        with patch("perf.cmp._cfg.perfconfig_list", return_value=[]):
            out = compare(self._df(), baseline="base")
        self.assertEqual(
            sorted(out["event"].unique().tolist()),
            ["cycles/operations", "instructions/operations"],
        )


class TestComparePaths(unittest.TestCase):
    def test_compare_without_mode_grouping(self):
        out = comp.compare(
            _frame(modes=("latency", "throughput")),
            event=["cycles"],
            baseline="a",
            groupby=[],
        )
        self.assertFalse(out.empty)
        self.assertIn("mode", out.columns)

    def test_compare_with_data_strata(self):
        out = comp.compare(
            _frame(), event=["cycles"], baseline="a", groupby=["mode", "data.rdi"]
        )
        self.assertFalse(out.empty)

    def test_missing_baseline_variant_raises(self):
        with self.assertRaises(ValueError):
            comp.compare(_frame(), event=["cycles"], baseline="missing")

    def test_only_one_variant_prints_baseline_row(self):
        out = comp.compare(_frame(names=("a",)), event=["cycles"], baseline="a")
        self.assertEqual(set(out["challenger"].tolist()), {""})


class TestCmpPure(unittest.TestCase):
    def test_data_columns_and_hashable(self):
        from perf.cmp import _data_columns, _hashable_data_value

        self.assertEqual(_data_columns(None), [])
        self.assertNotEqual(_hashable_data_value(None), "")
        self.assertIsInstance(_hashable_data_value({1, 2}), str)
        self.assertIsInstance(_hashable_data_value([1, 2]), tuple)
        self.assertIsInstance(_hashable_data_value(np.array([1, 2])), tuple)
        self.assertIsInstance(_hashable_data_value({"a": [1, 2]}), tuple)

    def test_welch_small_n(self):

        out = welch_ttest([0, 0], [0, 0])
        self.assertIn("p_value", out)
        self.assertIn("n_a", out)

    def test_special_numeric_helpers(self):
        from perf.cmp import (
            _betacf,
            _betainc,
            _norm_cdf,
            _t_cdf,
            _t_two_sided_p,
        )

        self.assertAlmostEqual(_norm_cdf(0.0), 0.5, places=6)
        self.assertTrue(math.isnan(_norm_cdf("bad")))
        self.assertGreater(_betacf(1.0, 1.0, 0.5), 0.0)
        self.assertGreater(_betainc(1.0, 1.0, 0.5), 0.0)
        self.assertTrue(math.isnan(_betainc(0.0, 1.0, 0.5)))
        self.assertTrue(math.isnan(_betainc(1.0, 0.0, 0.5)))
        self.assertTrue(math.isnan(_betainc("bad", 1.0, 0.5)))
        self.assertTrue(math.isnan(_betainc(1.0, 1.0, float("nan"))))
        self.assertEqual(_betainc(1.0, 1.0, 0.0), 0.0)
        self.assertEqual(_betainc(1.0, 1.0, 1.0), 1.0)
        self.assertAlmostEqual(_t_cdf(0.0, 5.0), 0.5, places=5)
        self.assertEqual(_t_cdf(float("-inf"), 5.0), 0.0)
        self.assertEqual(_t_cdf(float("inf"), 5.0), 1.0)
        self.assertTrue(math.isnan(_t_cdf(float("nan"), 5.0)))
        self.assertTrue(math.isnan(_t_cdf("bad", 5.0)))
        self.assertTrue(math.isnan(_t_cdf(1.0, 0.0)))
        self.assertGreater(_t_two_sided_p(2.0, 5.0), 0.0)
        self.assertTrue(math.isnan(_t_two_sided_p(float("nan"), 5.0)))
        self.assertEqual(_t_two_sided_p(float("inf"), 5.0), 0.0)
        self.assertTrue(math.isnan(_t_two_sided_p("bad", 5.0)))
        self.assertTrue(math.isnan(_t_two_sided_p(1.0, 0.0)))

    def test_critical_and_effect_size_edges(self):
        from perf.cmp import (
            _min_n_for_alpha,
            _pct_ci_from_log_t,
            _required_n_from_stats,
        )

        self.assertAlmostEqual(
            comp.t_critical(0.05, float("inf")), comp.z_critical(0.05), places=5
        )
        for df in (0.0, -1.0, 1.0):
            value = comp.t_critical(0.05, df)
            self.assertTrue(math.isfinite(value))
            self.assertGreater(value, comp.z_critical(0.05))
        self.assertAlmostEqual(
            comp.t_critical(0.05, "bad"), comp.z_critical(0.05), places=5
        )
        for alpha in (0.0, 1.0, -1.0):
            with self.assertRaises(ValueError):
                comp.t_critical(alpha)
        self.assertGreaterEqual(_min_n_for_alpha(0.05), 2)
        self.assertTrue(math.isfinite(_required_n_from_stats(1.0, 1.0, 0.5, 0.05, 0.8)))
        self.assertTrue(math.isnan(_required_n_from_stats(1.0, 1.0, 0.0)))
        self.assertTrue(math.isnan(_required_n_from_stats(1.0, 1.0, 0.5, power="bad")))
        low, high = _pct_ci_from_log_t(0.1, 0.05, 10.0)
        self.assertLessEqual(low, high)
        point = (math.exp(0.1) - 1.0) * 100.0
        self.assertEqual(_pct_ci_from_log_t(0.1, 0.0, 10.0), (point, point))
        nan_low, nan_high = _pct_ci_from_log_t("bad", 0.05, 10.0)
        self.assertTrue(math.isnan(nan_low) and math.isnan(nan_high))
        nan_low, nan_high = _pct_ci_from_log_t(0.1, -1.0, 10.0)
        self.assertTrue(math.isnan(nan_low) and math.isnan(nan_high))

    def test_resampling_and_clt_edges(self):
        from perf.cmp import _bootstrap_ci, _jackknife, _per_operation

        empty_ci = _bootstrap_ci(np.array([]), np.array([1.0]))
        self.assertTrue(math.isnan(empty_ci[0]) and math.isnan(empty_ci[1]))
        small_ci = _bootstrap_ci(np.array([1.0]), np.array([2.0]))
        self.assertTrue(math.isnan(small_ci[0]) and math.isnan(small_ci[1]))
        self.assertTrue(math.isnan(comp.permutation_test([], [1.0])))
        self.assertTrue(math.isnan(comp.permutation_test([1.0], [])))
        self.assertTrue(math.isnan(comp.bootstrap_ci([1.0], [2.0])[0]))
        self.assertTrue(math.isnan(comp.gmean_bootstrap_ci([-1.0, 2.0], [1.0, 2.0])[0]))
        self.assertEqual(_jackknife(np.array([1.0]), np.array([2.0, 3.0])).size, 0)
        self.assertGreater(
            _jackknife(np.array([1.0, 2.0, 3.0]), np.array([2.0, 3.0, 4.0])).size,
            0,
        )
        self.assertGreater(
            _jackknife(
                np.array([1.0, 2.0, 3.0]),
                np.array([2.0, 3.0, 4.0]),
                log=True,
            ).size,
            0,
        )
        self.assertTrue(
            math.isfinite(comp.clt_test([1.0, 2.0, 3.0], [2.0, 3.0, 4.0])["p_value"])
        )
        self.assertTrue(
            math.isfinite(
                comp.clt_test([-1.0, -2.0, -3.0], [-2.0, -3.0, -4.0], alpha=0.05)[
                    "p_value"
                ]
            )
        )
        self.assertEqual(_per_operation(pd.DataFrame({"name": ["a"]})), None)

    def test_data_and_baseline_helpers(self):
        from perf.cmp import (
            _config_columns,
            _detect_variant,
            _eval_events,
            _hashable_data_value,
            _param_columns,
            _resolve_baseline,
        )

        df = pd.DataFrame(
            {
                "name": ["a", "b"],
                "config.branch": ["p", "u"],
                "data.rdi": [[1], [2]],
                "cycles": [1.0, 2.0],
            }
        )
        self.assertEqual(_config_columns(df), ["config.branch"])
        self.assertEqual(_param_columns(df), ["config.branch", "data.rdi"])
        self.assertEqual(_config_columns(None), [])
        self.assertEqual(_detect_variant(df), "name")
        src = pd.DataFrame({"__source__": ["a.json", "b.json"]})
        self.assertEqual(_detect_variant(src, "__source__"), "__source__")
        self.assertEqual(_resolve_baseline(["a", "b"]), "a")
        self.assertEqual(
            _resolve_baseline(["/x/a.json", "/x/b.json"], "a.json"), "/x/a.json"
        )
        self.assertEqual(_resolve_baseline(["a-12345678", "b"], "a"), "a-12345678")
        with self.assertRaises(ValueError):
            _resolve_baseline([])
        with self.assertRaises(ValueError):
            _resolve_baseline(["a"], "missing")
        out_df, events = _eval_events(df, ["cycles", "cycles * 2", "cycles + missing"])
        self.assertEqual(events, ["cycles", "cycles * 2"])
        self.assertIn("cycles * 2", out_df.columns)
        out_df, events = _eval_events(df, ["missing name"])
        self.assertEqual(events, [])
        out_df, events = _eval_events(df, "cycles")
        self.assertEqual(events, [])
        self.assertIsInstance(_hashable_data_value({"a": [1]}), tuple)
        with patch.object(comp, "metric_columns", side_effect=RuntimeError("bad")):
            self.assertEqual(_config_columns(None), [])


if __name__ == "__main__":
    unittest.main()
