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

import functools
import math
import re
from itertools import combinations
from pathlib import Path

import numpy as np
import pandas as pd

from . import cfg as _cfg
from .core import _split_list, _text
from .data import (
    _CONFIG_PREFIX,
    _DATA_PREFIX,
    _SOURCE_COL,
    _inject_baselines,
    data_columns as _data_columns_all,
    derived_metrics,
    expand_aliases,
    expand_names,
    metric_columns,
    query,
    quote_columns,
    resolve_groupby,
    split_spec,
    strip_run_id as _strip_run_id,
)
from .util import begin_stage, end_stage, with_progress

__all__ = [
    "bootstrap_ci",
    "clt_test",
    "compare",
    "gmean_bootstrap_ci",
    "gmean_welch_ttest",
    "permutation_test",
    "t_critical",
    "welch_ttest",
    "z_critical",
]

_EXACT_PERMUTATION_LIMIT = 20000
_RESAMPLE_SEED = 0
_MISSING_SENTINEL = "\x00__perf_missing__\x00"
_MIN_SAMPLES = 2
_CORRECTIONS = ("holm", "bh", "none")


@functools.cache
def z_critical(alpha=None):
    alpha = _cfg.alpha_value(alpha)
    if not 0.0 < alpha < 1.0:
        raise ValueError(f"alpha must be in (0, 1), got {alpha!r}")
    return _ndtri(1.0 - alpha / 2.0)


@functools.lru_cache(maxsize=512)
def t_critical(alpha=None, df=float("inf")):
    alpha = _cfg.alpha_value(alpha)
    if not 0.0 < alpha < 1.0:
        raise ValueError(f"alpha must be in (0, 1), got {alpha!r}")
    try:
        df = float(df)
    except (TypeError, ValueError):
        df = float("inf")
    if not math.isfinite(df) or df <= 1.0:
        if not math.isfinite(df):
            return z_critical(alpha)
        df = 1.0
    target = 1.0 - alpha / 2.0
    lo, hi = 0.0, 1.0
    for _ in range(64):
        if _t_cdf(hi, df) >= target:
            break
        hi *= 2.0
    for _ in range(128):
        mid = (lo + hi) / 2.0
        if _t_cdf(mid, df) < target:
            lo = mid
        else:
            hi = mid
        if hi - lo <= 1e-12 * max(1.0, hi):
            break
    return (lo + hi) / 2.0


def welch_ttest(a, b, alpha=None):
    alpha = _cfg.alpha_or_default(alpha)
    sa, sb = _summarize(a), _summarize(b)
    empty = _empty_mean_result(sa["n"], sb["n"], sa, sb)
    if sa["n"] < _MIN_SAMPLES or sb["n"] < _MIN_SAMPLES:
        return empty
    r = _welch_from_stats(
        sa["mean"],
        sa["se"],
        sa["n"],
        sb["mean"],
        sb["se"],
        sb["n"],
        alpha,
    )
    if not math.isfinite(_as_float(r.get("p_value"))):
        out = dict(empty)
        out.update(r)
        return out
    try:
        diff_pct = r["diff"] / sa["mean"] * 100.0 if sa["mean"] else float("nan")
    except (TypeError, ZeroDivisionError):
        diff_pct = float("nan")
    try:
        significant = bool(r["p_value"] < float(alpha))
    except (TypeError, ValueError):
        significant = False
    n_required = _required_n_from_stats(
        sa["std"], sb["std"], abs(r["diff"]), alpha=alpha
    )
    return {
        "n_a": sa["n"],
        "n_b": sb["n"],
        "mean_a": sa["mean"],
        "mean_b": sb["mean"],
        "std_a": sa["std"],
        "std_b": sb["std"],
        "se_a": sa["se"],
        "se_b": sb["se"],
        "diff": r["diff"],
        "diff_pct": diff_pct,
        "se_diff": r["se_diff"],
        "t": r["t"],
        "z": r["t"],
        "df": r["df"],
        "p_value": r["p_value"],
        "significant": significant,
        "ci_low": r["ci_low"],
        "ci_high": r["ci_high"],
        "n_required": n_required,
    }


def gmean_welch_ttest(a, b, alpha=None):
    alpha = _cfg.alpha_or_default(alpha)
    xa, xb = _clean(a), _clean(b)
    empty = _empty_ratio_result(xa.size, xb.size)
    if xa.size < _MIN_SAMPLES or xb.size < _MIN_SAMPLES:
        return empty
    if np.any(xa <= 0) or np.any(xb <= 0):
        return empty
    la, lb = np.log(xa), np.log(xb)
    sa, sb = _summarize(la), _summarize(lb)
    r = _welch_from_stats(
        sa["mean"],
        sa["se"],
        sa["n"],
        sb["mean"],
        sb["se"],
        sb["n"],
        alpha,
    )
    try:
        gmean_a = float(math.exp(sa["mean"]))
        gmean_b = float(math.exp(sb["mean"]))
        diff_pct = (gmean_b / gmean_a - 1.0) * 100.0 if gmean_a else float("nan")
        ci_low, ci_high = _pct_ci_from_log_t(r["diff"], r["se_diff"], r["df"], alpha)
    except (TypeError, ValueError, ZeroDivisionError, OverflowError):
        gmean_a, gmean_b, diff_pct = float("nan"), float("nan"), float("nan")
        ci_low, ci_high = float("nan"), float("nan")
    try:
        significant = bool(r["p_value"] < float(alpha))
    except (TypeError, ValueError):
        significant = False
    n_required = _required_n_from_stats(
        sa["std"], sb["std"], abs(r["diff"]), alpha=alpha
    )
    return {
        "n_a": sa["n"],
        "n_b": sb["n"],
        "gmean_a": gmean_a,
        "gmean_b": gmean_b,
        "diff_pct": diff_pct,
        "t": r["t"],
        "z": r["t"],
        "df": r["df"],
        "p_value": r["p_value"],
        "significant": significant,
        "ci_low": ci_low,
        "ci_high": ci_high,
        "n_required": n_required,
    }


def permutation_test(a, b, permutations=None):
    permutations = _cfg.permutations_value(permutations)
    xa, xb = _clean(a), _clean(b)
    if xa.size < 1 or xb.size < 1:
        return float("nan")
    p = _permutation_p(xa, xb, permutations)
    try:
        return p if math.isfinite(float(p)) else float("nan")
    except (TypeError, ValueError):
        return float("nan")


def bootstrap_ci(a, b, alpha=None, resamples=None):
    xa, xb = _clean(a), _clean(b)
    return _bootstrap_ci(
        xa,
        xb,
        alpha=_cfg.alpha_or_default(alpha),
        resamples=_cfg.resamples_value(resamples),
        log=False,
    )


def gmean_bootstrap_ci(a, b, alpha=None, resamples=None):
    xa, xb = _clean(a), _clean(b)
    return _bootstrap_ci(
        xa,
        xb,
        alpha=_cfg.alpha_or_default(alpha),
        resamples=_cfg.resamples_value(resamples),
        log=True,
    )


def clt_test(a, b, alpha=None):
    xa, xb = _clean(a), _clean(b)
    alpha = _safe_alpha(alpha)
    m = welch_ttest(xa, xb, alpha=alpha)
    g = gmean_welch_ttest(xa, xb, alpha=alpha)
    positive = xa.size >= _MIN_SAMPLES and xb.size >= _MIN_SAMPLES
    try:
        positive = bool(positive and np.all(xa > 0) and np.all(xb > 0))
    except Exception:
        positive = False
    p_perm_mean = (
        _permutation_p(xa, xb)
        if xa.size >= _MIN_SAMPLES and xb.size >= _MIN_SAMPLES
        else float("nan")
    )
    p_perm_gmean = _permutation_p(np.log(xa), np.log(xb)) if positive else float("nan")
    candidates = [
        m.get("p_value"),
        g.get("p_value"),
        p_perm_mean,
        p_perm_gmean,
    ]
    finite = []
    for value in candidates:
        try:
            value = float(value)
        except (TypeError, ValueError):
            continue
        if math.isfinite(value):
            finite.append(value)
    p = max(finite) if finite else float("nan")
    if positive and math.isfinite(_as_float(g.get("diff_pct"))):
        diff = g["diff_pct"]
        try:
            ci_low, ci_high = _bootstrap_ci(xa, xb, alpha=alpha, log=True)
        except Exception:
            ci_low, ci_high = float("nan"), float("nan")
        fallback = (g.get("ci_low"), g.get("ci_high"))
        n_required = g.get("n_required")
    else:
        diff = m.get("diff_pct")
        try:
            ci_low, ci_high = _bootstrap_ci(xa, xb, alpha=alpha, log=False)
        except Exception:
            ci_low, ci_high = float("nan"), float("nan")
        mean_a = _as_float(m.get("mean_a"))
        try:
            scale = 100.0 / mean_a if mean_a else float("nan")
        except ZeroDivisionError:
            scale = float("nan")
        fallback = (
            _as_float(m.get("ci_low")) * scale,
            _as_float(m.get("ci_high")) * scale,
        )
        n_required = m.get("n_required")
    if not (math.isfinite(_as_float(ci_low)) and math.isfinite(_as_float(ci_high))):
        ci_low, ci_high = fallback
    try:
        if (
            math.isfinite(_as_float(ci_low))
            and math.isfinite(_as_float(ci_high))
            and math.isfinite(_as_float(diff))
        ):
            ci_low = min(float(ci_low), float(diff))
            ci_high = max(float(ci_high), float(diff))
    except (TypeError, ValueError):
        ci_low, ci_high = float("nan"), float("nan")
    try:
        significant = bool(p < alpha and math.isfinite(float(diff)))
    except (TypeError, ValueError):
        significant = False
    out = dict(m)
    out["diff_pct"] = diff
    out["diff"] = diff
    out["p_value"] = p
    out["p_mean"] = m.get("p_value")
    out["p_gmean"] = g.get("p_value")
    out["p_perm_mean"] = p_perm_mean
    out["p_perm_gmean"] = p_perm_gmean
    out["significant"] = significant
    out["ci_low"] = ci_low
    out["ci_high"] = ci_high
    out["n_required"] = n_required
    out["n_a"] = int(xa.size)
    out["n_b"] = int(xb.size)
    return out


def _configured_events(df):
    expr_list = _cfg.perfconfig_list("compare", "event")
    if not expr_list:
        return None
    refs = set()
    for expr in expr_list:
        refs.update(
            re.findall(r"(?<![\w.])([A-Za-z_][A-Za-z0-9_]*)(?!\s*\()", str(expr))
        )
    if refs and refs <= set(df.columns):
        return expr_list
    return None


@with_progress(3, "comparing")
def compare(
    df,
    event=None,
    baseline=None,
    alpha=None,
    on=None,
    variant=None,
    filter=None,
    correction=None,
    groupby=None,
    quiet=False,  # pylint: disable=unused-argument
):
    begin_stage("prepare")
    if not isinstance(df, pd.DataFrame):
        raise ValueError("compare expects a pandas DataFrame")
    if filter:
        df = query(df, filter)
    alpha = _cfg.alpha_value(alpha)
    if correction is None:
        correction = _cfg.perfconfig_scalar("compare", "correction")
    if not 0.0 < alpha < 1.0:
        raise ValueError(f"alpha must be in (0, 1), got {alpha!r}")
    correction = str(correction or "none").lower()
    if correction not in _CORRECTIONS:
        raise ValueError(
            f"correction must be one of {', '.join(_CORRECTIONS)}, got {correction!r}"
        )
    rec = df
    if "name" not in rec.columns and "sym" in rec.columns:
        rec = rec.copy()
        rec["name"] = rec["sym"].astype(str)
        if "mode" not in rec.columns:
            rec["mode"] = "record"
    try:
        index_names = {str(n) for n in (rec.index.names or []) if n is not None}
        requested_on = (
            _cfg.perfconfig_list("compare", "on")
            if on is None
            else _split_list(expand_aliases(on), expand=False)
        )
        if index_names & ({"name", "file", "mode"} | set(requested_on or ())):
            rec = rec.reset_index()
    except Exception:
        pass
    if groupby is None and on is None:
        groupby = ",".join(_cfg.groupby_default("compare"))
    if groupby:
        on = resolve_groupby(rec, groupby, default_groupby=[])
    if variant is None:
        variant = _detect_variant(rec)
    keys = [c for c in _resolve_on(rec, on) if c != variant]
    if variant not in rec.columns:
        raise ValueError(f"variant column {variant!r} not found in data")
    if event is None:
        requested = _configured_events(rec)
        if not requested:
            requested = _per_operation(rec)
        if not requested and "sym" in rec.columns:
            try:
                requested = [
                    c for c in metric_columns(rec) if c not in ("pid", "ip")
                ] or None
            except Exception:
                requested = None
    else:
        try:
            requested = _split_list(expand_aliases(event), expand=False)
        except Exception:
            requested = [event] if isinstance(event, str) else list(event or [])
    if requested:
        requested = expand_names(
            rec, requested, pool=metric_columns(rec) + _data_columns_all(rec)
        )
    rec, events = _eval_events(rec, requested)
    events = list(
        dict.fromkeys(
            e
            for e in (events or [])
            if e not in ("iterations", "operations", "threads", "tid")
        )
    )
    if not events:
        raise ValueError("no metric columns found in data")

    def _label(v):
        try:
            return _text(v) or str(v)
        except Exception:
            return str(v)

    all_variants = {_label(v): True for v in rec[variant].tolist()}
    base_label = _resolve_baseline(all_variants, baseline)
    if on is None:
        for column in _param_columns(rec, exclude=[variant]):
            if column not in keys:
                keys.append(column)
    if "mode" in keys and "mode" in rec.columns:
        modes = list(pd.unique(rec["mode"].dropna()))
        nulls = rec["mode"].isna()
        if modes and bool(nulls.any()):
            rec = rec.copy()
            wildcard = rec[nulls]
            rec = pd.concat(
                [rec] + [wildcard.assign(mode=m) for m in modes], ignore_index=True
            )
    group_keys = list(keys)
    groups = _group_frames(rec, group_keys)
    strata_cols = []
    rows = []

    def _inconclusive(match, event, baseline, challenger, mode_out, extra=None):
        rows.append(
            {
                **match,
                **(extra or {}),
                "event": event,
                "baseline": baseline,
                "challenger": challenger,
                "mode": mode_out,
                "ci_low": float("nan"),
                "ci_high": float("nan"),
                "p_value": float("nan"),
                "p_adjusted": float("nan"),
                "alpha": alpha,
                "significant": False,
                "n_a": float("nan"),
                "n_b": float("nan"),
                "n_required": float("nan"),
                "diff": float("nan"),
            }
        )

    def _baseline_rows(sub, match, variants):
        if not variants:
            return
        group_base = base_label if base_label in variants else sorted(variants)[0]
        if "mode" in sub.columns and "mode" not in match:
            fallback = [(label, variants[label]) for label in sorted(variants)]
        else:
            fallback = [(group_base, variants[group_base])]
        for base_name, base_frame in fallback:
            mode_values = [match.get("mode", "")]
            if "mode" in sub.columns and "mode" not in match:
                try:
                    found = list(pd.unique(base_frame["mode"].dropna()))
                except Exception:
                    found = []
                if found:
                    mode_values = [_text(value) for value in found]
                elif bool(base_frame["mode"].isna().any()):
                    mode_values = [""]
            for event in events:
                if event not in sub.columns:
                    continue
                for mode_out in mode_values:
                    _inconclusive(match, event, base_name, "", mode_out)

    end_stage()
    begin_stage("compare")
    for sub in groups:
        if group_keys:
            try:
                first = sub.iloc[0]
                match = {}
                for k in group_keys:
                    if str(k).startswith(_DATA_PREFIX):
                        match[k] = first[k]
                    else:
                        match[k] = _text(first[k])
            except Exception:
                match = {}
        else:
            match = {}
        try:
            variants = {
                _label(v): frame for v, frame in sub.groupby(variant, dropna=False)
            }
        except Exception:
            variants = {}
        if not variants:
            continue
        group_base = base_label if base_label in variants else sorted(variants)[0]
        if len(variants) < 2:
            _baseline_rows(sub, match, variants)
            continue
        group_rows = len(rows)
        base = variants[group_base]
        for label in sorted(variants):
            if label == group_base:
                continue
            frame = variants[label]
            if variant != "mode" and "mode" in rec.columns and "mode" not in keys:
                try:
                    base_modes = set(base["mode"].dropna().astype(str).tolist())
                    frame_modes = set(frame["mode"].dropna().astype(str).tolist())
                except Exception:  # pragma: no cover
                    base_modes = set()
                    frame_modes = set()
                shared = base_modes & frame_modes
                if not shared and (base_modes or frame_modes):
                    for event_name in events:
                        _inconclusive(
                            match,
                            event_name,
                            group_base,
                            label,
                            match.get("mode", ""),
                        )
                    continue
                pairs = []
                for m in sorted(shared) if shared else [None]:
                    try:
                        if m is None:
                            pairs.append((m, base, frame))
                        else:
                            pairs.append(
                                (
                                    m,
                                    base[base["mode"].astype(str) == m],
                                    frame[frame["mode"].astype(str) == m],
                                )
                            )
                    except Exception:
                        continue
            else:
                pairs = [(None, base, frame)]
            try:
                sliced = []
                for m, base_m, frame_m in pairs:
                    try:
                        s = (
                            _stratified_groups(base_m, frame_m, strata_cols)
                            if strata_cols
                            else []
                        )
                    except Exception:
                        s = []
                    sliced.append((m, base_m, frame_m, s))
            except Exception:
                sliced = [(m, base_m, frame_m, []) for m, base_m, frame_m in pairs]
            for m, base_m, frame_m, strata in sliced:
                mode_out = match.get("mode", m if m is not None else "")
                for event_name in events:
                    if (
                        event_name not in base_m.columns
                        or event_name not in frame_m.columns
                    ):
                        _inconclusive(match, event_name, group_base, label, mode_out)
                        continue
                    try:
                        b_vals = base_m[event_name]
                        f_vals = frame_m[event_name]
                    except Exception:
                        _inconclusive(match, event_name, group_base, label, mode_out)
                        continue
                    if not _can_compare(b_vals, f_vals):
                        _inconclusive(match, event_name, group_base, label, mode_out)
                        continue
                    try:
                        r = clt_test(b_vals, f_vals, alpha=alpha)
                    except Exception:
                        _inconclusive(match, event_name, group_base, label, mode_out)
                        continue
                    try:
                        if not math.isfinite(float(r["p_value"])):
                            _inconclusive(
                                match, event_name, group_base, label, mode_out
                            )
                            continue
                    except (TypeError, ValueError):
                        _inconclusive(match, event_name, group_base, label, mode_out)
                        continue
                    rows.append(
                        {
                            **match,
                            "event": event_name,
                            "baseline": group_base,
                            "challenger": label,
                            "mode": mode_out,
                            "ci_low": r["ci_low"],
                            "ci_high": r["ci_high"],
                            "p_value": r["p_value"],
                            "p_adjusted": float("nan"),
                            "alpha": alpha,
                            "significant": bool(r["significant"]),
                            "n_a": r.get("n_a", float("nan")),
                            "n_b": r.get("n_b", float("nan")),
                            "n_required": r.get("n_required", float("nan")),
                            "diff": r["diff"],
                        }
                    )
                    for data_vals, b_sub, f_sub in strata:
                        extra = dict(data_vals)
                        try:
                            bb = b_sub[event_name]
                            ff = f_sub[event_name]
                        except Exception:
                            _inconclusive(
                                match, event_name, group_base, label, mode_out, extra
                            )
                            continue
                        if not _can_compare(bb, ff):
                            _inconclusive(
                                match, event_name, group_base, label, mode_out, extra
                            )
                            continue
                        try:
                            rd = clt_test(bb, ff, alpha=alpha)
                        except Exception:
                            _inconclusive(
                                match, event_name, group_base, label, mode_out, extra
                            )
                            continue
                        try:
                            if not math.isfinite(float(rd["p_value"])):
                                _inconclusive(
                                    match,
                                    event_name,
                                    group_base,
                                    label,
                                    mode_out,
                                    extra,
                                )
                                continue
                        except (TypeError, ValueError):
                            _inconclusive(
                                match, event_name, group_base, label, mode_out, extra
                            )
                            continue
                        rows.append(
                            {
                                **match,
                                **extra,
                                "event": event_name,
                                "baseline": group_base,
                                "challenger": label,
                                "mode": mode_out,
                                "ci_low": rd["ci_low"],
                                "ci_high": rd["ci_high"],
                                "p_value": rd["p_value"],
                                "p_adjusted": float("nan"),
                                "alpha": alpha,
                                "significant": bool(rd["significant"]),
                                "n_a": rd.get("n_a", float("nan")),
                                "n_b": rd.get("n_b", float("nan")),
                                "n_required": rd.get("n_required", float("nan")),
                                "diff": rd["diff"],
                            }
                        )
        if len(rows) == group_rows:
            _baseline_rows(sub, match, variants)
    end_stage()
    begin_stage("adjust")
    if not rows:
        raise ValueError(
            f"no comparable groups: need at least 2 {variant} variants sharing "
            f"the same group (baseline {base_label!r} never co-occurs "
            "with another variant)"
        )
    try:
        effective_strata = []
        for c in strata_cols:
            try:
                seen = set()
                for r in rows:
                    try:
                        v = r.get(c)
                    except Exception:
                        continue
                    if v is None:
                        continue
                    try:
                        if pd.isna(v):
                            continue
                    except Exception:
                        pass
                    try:
                        seen.add(_hashable_data_value(v))
                    except Exception:  # pragma: no cover
                        try:
                            seen.add(str(v))
                        except Exception:
                            continue
                    if len(seen) > 1:
                        break
                if len(seen) > 1:
                    effective_strata.append(c)
            except Exception:
                continue
    except Exception:
        effective_strata = list(strata_cols)
    try:
        reserved = {
            "baseline",
            "challenger",
            "mode",
            "event",
            "diff",
            "ci_low",
            "ci_high",
            "p_value",
            "p_adjusted",
            "alpha",
            "significant",
            "n_a",
            "n_b",
            "n_required",
            *effective_strata,
        }
        cand = []
        for r in rows:
            try:
                keys_r = list(r.keys())
            except Exception:
                continue
            for k in keys_r:
                if k in reserved or k in cand:
                    continue
                cand.append(k)
        order = ["file", "name"]
        leading = [c for c in order if c in cand]
        leading += [c for c in cand if c not in order]
        effective_leading = []
        for c in leading:
            try:
                for r in rows:
                    try:
                        v = r.get(c)
                    except Exception:
                        continue
                    if v is None:
                        continue
                    try:
                        if pd.isna(v):
                            continue
                    except Exception:
                        pass
                    try:
                        if str(v).strip() == "":
                            continue
                    except Exception:
                        pass
                    effective_leading.append(c)
                    break
            except Exception:
                continue
    except Exception:
        effective_leading = []
    data_leading = [c for c in effective_leading if str(c).startswith(_DATA_PREFIX)]
    config_leading = [c for c in effective_leading if str(c).startswith(_CONFIG_PREFIX)]
    identity_leading = [
        c
        for c in effective_leading
        if c not in data_leading and c not in config_leading
    ]
    cols = [
        *identity_leading,
        "baseline",
        "challenger",
        "mode",
        "event",
        *config_leading,
        *data_leading,
        *effective_strata,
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
    ]
    out = pd.DataFrame(rows, columns=cols)
    try:
        out["p_adjusted"] = _adjust_pvalues(out["p_value"].tolist(), correction)
        out["significant"] = [
            bool(float(p) < alpha) if math.isfinite(_as_float(p)) else False
            for p in out["p_adjusted"].tolist()
        ]
    except Exception:
        pass
    out.attrs["alpha"] = alpha
    out.attrs["on"] = keys
    out.attrs["variant"] = variant
    out.attrs["correction"] = correction
    end_stage()
    return out


def _group_frames(df, keys):
    if not keys:
        return [df]
    try:
        work = df.copy()
        temp = []
        for i, key in enumerate(keys):
            name = f"__perf_group_{i}"
            work[name] = work[key].map(_hashable_data_value)
            temp.append(name)
        return [
            frame
            for _, frame in work.groupby(temp, dropna=False, sort=False, observed=True)
        ]
    except Exception:
        return [df]


def _detect_variant(df, source_col=_SOURCE_COL):
    try:
        n_names = df["name"].nunique(dropna=False) if "name" in df.columns else 0
    except Exception:
        n_names = 0
    try:
        n_files = df["file"].nunique(dropna=False) if "file" in df.columns else 0
    except Exception:
        n_files = 0
    try:
        n_src = df[source_col].nunique(dropna=False) if source_col in df.columns else 1
    except Exception:
        n_src = 1
    if n_names >= 2:
        try:
            key = df["name"].fillna("").astype(str)
            run = key.copy()
            if "file" in df.columns:
                run = run + "\x00" + df["file"].fillna("").astype(str)
            if source_col in df.columns:
                run = run + "\x00" + df[source_col].fillna("").astype(str)
            nested = run.groupby(key, dropna=False).nunique(dropna=False) <= 1
            if bool(nested.all()):
                return "name"
        except Exception:
            pass
    if n_files >= 2:
        return "file"
    if n_src >= 2:
        return source_col
    return "name"


def _per_operation(df):
    try:
        derived = derived_metrics(df)
    except Exception:
        return None
    per_thread = False
    try:
        if "threads" in df.columns:
            threads = pd.to_numeric(df["threads"], errors="coerce")
            clean = threads.dropna()
            per_thread = bool(len(clean) and bool((clean != 1).any()))
    except Exception:
        per_thread = False
    if per_thread:
        threaded = [d for d in derived if str(d).endswith("/operations/threads")]
        if threaded:
            return threaded
        threaded = [d for d in derived if str(d).endswith("/threads")]
        if threaded:
            return threaded
    return [d for d in derived if str(d).endswith("/operations")] or None


def _eval_events(df, events):
    try:
        df = df.copy()
    except Exception:
        pass
    if events is None:
        wanted = []
    else:
        try:
            wanted = list(events)
        except TypeError:
            wanted = [events]
    wanted = split_spec(expand_aliases(wanted))
    if not wanted:
        try:
            wanted = metric_columns(df) + derived_metrics(df)
        except Exception:
            wanted = metric_columns(df)
    out = []
    created = []
    counter = [0]
    for name in wanted:
        if name in df.columns:
            out.append(name)
            continue
        try:
            expression = name
            if isinstance(name, str):
                expression, temps = _inject_baselines(df, name, counter)
                created.extend(temps)
            expr = quote_columns(df, expression)
        except Exception:
            continue
        try:
            df[name] = df.eval(expr, engine="python")
        except Exception:
            continue
        out.append(name)
    for name in created:
        if name in df.columns:
            try:
                del df[name]
            except Exception:
                pass
    return df, out


@functools.cache
def _ndtri(p):
    if not 0.0 < p < 1.0:
        raise ValueError(f"p must be in (0, 1), got {p!r}")
    a = [
        -3.969683028665376e01,
        2.209460984245205e02,
        -2.759285104469687e02,
        1.383577518672690e02,
        -3.066479806614716e01,
        2.506628277459239e00,
    ]
    b = [
        -5.447609879822406e01,
        1.615858368580409e02,
        -1.556989798598866e02,
        6.680131188771972e01,
        -1.328068155288572e01,
    ]
    c = [
        -7.784894002430293e-03,
        -3.223964580411365e-01,
        -2.400758277161838e00,
        -2.549732539343734e00,
        4.374664141464968e00,
        2.938163982698783e00,
    ]
    d = [
        7.784695709041462e-03,
        3.224671290700398e-01,
        2.445134137142996e00,
        3.754408661907416e00,
    ]
    plow, phigh = 0.02425, 1.0 - 0.02425
    if p < plow:
        q = math.sqrt(-2.0 * math.log(p))
        return (((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5]) / (
            (((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1.0
        )
    if p > phigh:
        q = math.sqrt(-2.0 * math.log(1.0 - p))
        return -(
            ((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5]
        ) / ((((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1.0)
    q = p - 0.5
    r = q * q
    return (
        (((((a[0] * r + a[1]) * r + a[2]) * r + a[3]) * r + a[4]) * r + a[5])
        * q
        / (((((b[0] * r + b[1]) * r + b[2]) * r + b[3]) * r + b[4]) * r + 1.0)
    )


def _clean(values):
    try:
        arr = np.asarray(values, dtype=float)
    except (TypeError, ValueError):
        return np.asarray([], dtype=float)
    try:
        arr = arr[np.isfinite(arr)]
    except Exception:
        return np.asarray([], dtype=float)
    return arr


def _summarize(values):
    arr = _clean(values)
    n = int(arr.size)
    if n == 0:
        return {"n": 0, "mean": float("nan"), "std": float("nan"), "se": float("nan")}
    mean = float(arr.mean())
    if n < 2:
        return {"n": n, "mean": mean, "std": float("nan"), "se": float("nan")}
    std = float(arr.std(ddof=1))
    if math.isnan(std):
        std = 0.0
    se = float(std / math.sqrt(n))
    return {"n": n, "mean": mean, "std": std, "se": se}


def _as_float(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return float("nan")


def _safe_alpha(alpha):
    try:
        alpha = float(alpha)
    except (TypeError, ValueError):
        return _cfg.alpha_value()
    return alpha if 0.0 < alpha < 1.0 else _cfg.alpha_value()


@functools.lru_cache(maxsize=64)
def _min_n_for_alpha(alpha=None):
    alpha = _safe_alpha(alpha)
    n = _MIN_SAMPLES
    while n <= 10000:
        try:
            floor = 2.0 / math.comb(2 * n, n)
        except (ValueError, OverflowError):
            break
        if floor <= alpha:
            break
        n += 1
    return n


def _empty_mean_result(n_a, n_b, sa=None, sb=None):
    sa = sa or {}
    sb = sb or {}
    mean_a = _as_float(sa.get("mean", float("nan")))
    mean_b = _as_float(sb.get("mean", float("nan")))
    try:
        diff_pct = (mean_b - mean_a) / mean_a * 100.0 if mean_a else float("nan")
    except (TypeError, ZeroDivisionError):
        diff_pct = float("nan")
    return {
        "n_a": int(n_a),
        "n_b": int(n_b),
        "mean_a": mean_a,
        "mean_b": mean_b,
        "std_a": _as_float(sa.get("std", float("nan"))),
        "std_b": _as_float(sb.get("std", float("nan"))),
        "se_a": _as_float(sa.get("se", float("nan"))),
        "se_b": _as_float(sb.get("se", float("nan"))),
        "diff": float("nan"),
        "diff_pct": diff_pct,
        "se_diff": float("nan"),
        "t": float("nan"),
        "z": float("nan"),
        "df": float("nan"),
        "p_value": float("nan"),
        "significant": False,
        "ci_low": float("nan"),
        "ci_high": float("nan"),
        "n_required": float("nan"),
    }


def _empty_ratio_result(n_a, n_b):
    return {
        "n_a": int(n_a),
        "n_b": int(n_b),
        "gmean_a": float("nan"),
        "gmean_b": float("nan"),
        "diff_pct": float("nan"),
        "t": float("nan"),
        "z": float("nan"),
        "df": float("nan"),
        "p_value": float("nan"),
        "significant": False,
        "ci_low": float("nan"),
        "ci_high": float("nan"),
        "n_required": float("nan"),
    }


def _betacf(a, b, x):
    max_iter, eps, fpmin = 200, 3.0e-14, 1.0e-300
    qab, qap, qam = a + b, a + 1.0, a - 1.0
    c = 1.0
    d = 1.0 - qab * x / qap
    if abs(d) < fpmin:
        d = fpmin
    d = 1.0 / d
    h = d
    for m in range(1, max_iter + 1):
        m2 = 2 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1.0 + aa * d
        if abs(d) < fpmin:
            d = fpmin
        c = 1.0 + aa / c
        if abs(c) < fpmin:
            c = fpmin
        d = 1.0 / d
        h *= d * c
        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1.0 + aa * d
        if abs(d) < fpmin:
            d = fpmin
        c = 1.0 + aa / c
        if abs(c) < fpmin:
            c = fpmin
        d = 1.0 / d
        delta = d * c
        h *= delta
        if abs(delta - 1.0) < eps:
            break
    return h


def _betainc(a, b, x):
    try:
        a, b, x = float(a), float(b), float(x)
    except (TypeError, ValueError):
        return float("nan")
    if not (a > 0.0 and b > 0.0) or not math.isfinite(x):
        return float("nan")
    if x <= 0.0:
        return 0.0
    if x >= 1.0:
        return 1.0
    try:
        log_bt = (
            math.lgamma(a + b)
            - math.lgamma(a)
            - math.lgamma(b)
            + a * math.log(x)
            + b * math.log1p(-x)
        )
        bt = math.exp(log_bt)
        if x < (a + 1.0) / (a + b + 2.0):
            return bt * _betacf(a, b, x) / a
        return 1.0 - bt * _betacf(b, a, 1.0 - x) / b
    except (TypeError, ValueError, OverflowError):
        return float("nan")


def _norm_cdf(value):
    try:
        return 0.5 * math.erfc(-float(value) / math.sqrt(2.0))
    except (TypeError, ValueError, OverflowError):
        return float("nan")


def _t_cdf(value, df):
    try:
        value, df = float(value), float(df)
    except (TypeError, ValueError):
        return float("nan")
    if math.isnan(value):
        return float("nan")
    if not math.isfinite(value):
        return 0.0 if value < 0 else 1.0
    if not math.isfinite(df) or df > 1.0e7:
        return _norm_cdf(value)
    if df <= 0.0:
        return float("nan")
    tail = 0.5 * _betainc(df / 2.0, 0.5, df / (df + value * value))
    return 1.0 - tail if value >= 0.0 else tail


def _t_two_sided_p(value, df):
    try:
        value, df = float(value), float(df)
    except (TypeError, ValueError):
        return float("nan")
    if math.isnan(value):
        return float("nan")
    if not math.isfinite(value):
        return 0.0
    if not math.isfinite(df) or df > 1.0e7:
        try:
            return min(max(math.erfc(abs(value) / math.sqrt(2.0)), 0.0), 1.0)
        except (TypeError, ValueError, OverflowError):
            return float("nan")
    if df <= 0.0:
        return float("nan")
    p = _betainc(df / 2.0, 0.5, df / (df + value * value))
    try:
        return min(max(float(p), 0.0), 1.0)
    except (TypeError, ValueError):
        return float("nan")


def _welch_from_stats(mean_a, se_a, n_a, mean_b, se_b, n_b, alpha=None):
    alpha = _safe_alpha(alpha)
    try:
        diff = float(mean_b) - float(mean_a)
        var_a = float(se_a) ** 2
        var_b = float(se_b) ** 2
        n_a, n_b = int(n_a), int(n_b)
    except (TypeError, ValueError, OverflowError):
        return {
            "diff": float("nan"),
            "se_diff": float("nan"),
            "t": float("nan"),
            "df": float("nan"),
            "p_value": float("nan"),
            "ci_low": float("nan"),
            "ci_high": float("nan"),
        }
    if not (math.isfinite(diff) and math.isfinite(var_a) and math.isfinite(var_b)):
        return {
            "diff": diff,
            "se_diff": float("nan"),
            "t": float("nan"),
            "df": float("nan"),
            "p_value": float("nan"),
            "ci_low": float("nan"),
            "ci_high": float("nan"),
        }
    se_diff = math.sqrt(var_a + var_b)
    if se_diff == 0.0:
        if diff == 0.0:
            return {
                "diff": diff,
                "se_diff": 0.0,
                "t": 0.0,
                "df": float("inf"),
                "p_value": 1.0,
                "ci_low": diff,
                "ci_high": diff,
            }
        return {
            "diff": diff,
            "se_diff": 0.0,
            "t": math.inf if diff > 0.0 else -math.inf,
            "df": float("inf"),
            "p_value": 0.0,
            "ci_low": diff,
            "ci_high": diff,
        }
    numerator = (var_a + var_b) ** 2
    denominator = 0.0
    if n_a > 1:
        denominator += var_a**2 / (n_a - 1)
    if n_b > 1:
        denominator += var_b**2 / (n_b - 1)
    df = numerator / denominator if denominator > 0.0 else float("inf")
    t = diff / se_diff
    p = _t_two_sided_p(t, df)
    try:
        critical = t_critical(_cfg.alpha_value(alpha), df)
        ci_low = diff - critical * se_diff
        ci_high = diff + critical * se_diff
    except (TypeError, ValueError, OverflowError):
        ci_low = ci_high = float("nan")
    return {
        "diff": diff,
        "se_diff": se_diff,
        "t": t,
        "df": df,
        "p_value": p,
        "ci_low": ci_low,
        "ci_high": ci_high,
    }


def _pct_ci_from_log_t(diff_log, se_log, df, alpha=None):
    try:
        d = float(diff_log)
        se = float(se_log)
        critical = t_critical(_cfg.alpha_value(alpha), df)
    except (TypeError, ValueError):
        return float("nan"), float("nan")
    if not (math.isfinite(d) and math.isfinite(se) and se >= 0.0):
        return float("nan"), float("nan")
    if se == 0.0:
        try:
            pct = (math.exp(d) - 1.0) * 100.0
        except (OverflowError, ValueError):
            return float("nan"), float("nan")
        if not math.isfinite(pct):
            return float("nan"), float("nan")
        return pct, pct
    try:
        lo = (math.exp(d - critical * se) - 1.0) * 100.0
        hi = (math.exp(d + critical * se) - 1.0) * 100.0
    except (TypeError, ValueError, OverflowError):
        return float("nan"), float("nan")
    if not (math.isfinite(lo) and math.isfinite(hi)):
        return float("nan"), float("nan")
    return (lo, hi) if lo <= hi else (hi, lo)


def _required_n_from_stats(std_a, std_b, effect, alpha=None, power=None):
    alpha = _safe_alpha(alpha)
    try:
        power = _cfg.power_value(power)
    except (TypeError, ValueError):
        return float("nan")
    try:
        std_a, std_b, effect, power = (
            float(std_a),
            float(std_b),
            abs(float(effect)),
            float(power),
        )
    except (TypeError, ValueError):
        return float("nan")
    if not (math.isfinite(std_a) and math.isfinite(std_b)):
        return float("nan")
    if not math.isfinite(effect) or effect <= 0.0:
        return float("nan")
    try:
        n = (
            ((z_critical(alpha) + _ndtri(power)) ** 2)
            * (std_a**2 + std_b**2)
            / (effect**2)
        )
    except (TypeError, ValueError, OverflowError):
        return float("nan")
    if not math.isfinite(n):
        return float("nan")
    return max(_MIN_SAMPLES, _min_n_for_alpha(alpha), int(math.ceil(n)))


def _permutation_p(xa, xb, permutations=None):
    permutations = _cfg.permutations_value(permutations)
    xa, xb = _clean(xa), _clean(xb)
    n_a, n_b = int(xa.size), int(xb.size)
    if n_a < 1 or n_b < 1:
        return float("nan")
    total = n_a + n_b
    pool = np.concatenate([xa, xb])
    observed = float(xb.mean() - xa.mean())
    tolerance = 1e-12 * max(1.0, abs(observed))
    try:
        combos = math.comb(total, n_a)
    except (ValueError, OverflowError):
        combos = math.inf
    if total <= 40 and combos <= _EXACT_PERMUTATION_LIMIT:
        indices = np.array(list(combinations(range(total), n_a)), dtype=np.intp)
        selected = pool[indices]
        perm_means = selected.mean(axis=1)
        rest = (pool.sum() - selected.sum(axis=1)) / (total - n_a)
        stats = rest - perm_means
        count = int(np.count_nonzero(np.abs(stats) >= abs(observed) - tolerance))
        return count / float(combos)
    try:
        draws = max(100, int(permutations))
    except (TypeError, ValueError):
        draws = _cfg.permutations_value()
    rng = np.random.default_rng(_RESAMPLE_SEED)
    count = 0
    for _ in range(draws):
        perm = rng.permutation(pool)
        stats = perm[n_a:].mean() - perm[:n_a].mean()
        if abs(stats) >= abs(observed) - tolerance:
            count += 1
    return (count + 1.0) / (draws + 1.0)


def _jackknife(xa, xb, log=False):
    n_a, n_b = int(xa.size), int(xb.size)
    if n_a < 2 or n_b < 2:
        return np.asarray([], dtype=float)
    if log:
        la, lb = np.log(xa), np.log(xb)
        mean_a, mean_b = la.mean(), lb.mean()
        sum_a, sum_b = la.sum(), lb.sum()
        left = mean_b - (sum_a - la) / (n_a - 1)
        right = (sum_b - lb) / (n_b - 1) - mean_a
        return np.concatenate([left, right])
    mean_a, mean_b = xa.mean(), xb.mean()
    sum_a, sum_b = xa.sum(), xb.sum()
    with np.errstate(divide="ignore", invalid="ignore"):
        left_mean = (sum_a - xa) / (n_a - 1)
        right_mean = (sum_b - xb) / (n_b - 1)
        left = (mean_b - left_mean) / left_mean
        right = (right_mean - mean_a) / mean_a
    return np.concatenate([left, right])


def _bootstrap_ci(xa, xb, alpha=None, resamples=None, log=False):
    alpha = _safe_alpha(alpha)
    resamples = _cfg.resamples_value(resamples)
    xa, xb = _clean(xa), _clean(xb)
    n_a, n_b = int(xa.size), int(xb.size)
    if n_a < 2 or n_b < 2:
        return float("nan"), float("nan")
    if log and (np.any(xa <= 0) or np.any(xb <= 0)):
        return float("nan"), float("nan")
    la = np.log(xa) if log else xa
    lb = np.log(xb) if log else xb
    mean_a, mean_b = float(la.mean()), float(lb.mean())
    if log:
        point = mean_b - mean_a
    else:
        if mean_a == 0.0:
            return float("nan"), float("nan")
        point = (mean_b - mean_a) / mean_a
    if not math.isfinite(point):
        return float("nan"), float("nan")
    try:
        draws = max(100, int(resamples))
    except (TypeError, ValueError):
        draws = _cfg.resamples_value()
    rng = np.random.default_rng(_RESAMPLE_SEED)
    stats = np.empty(draws, dtype=float)
    chunk = max(1, 2_000_000 // max(n_a, n_b, 1))
    for start in range(0, draws, chunk):
        size = min(chunk, draws - start)
        idx_a = rng.integers(0, n_a, size=(size, n_a))
        idx_b = rng.integers(0, n_b, size=(size, n_b))
        if log:
            stats[start : start + size] = lb[idx_b].mean(axis=1) - la[idx_a].mean(
                axis=1
            )
        else:
            with np.errstate(divide="ignore", invalid="ignore"):
                boot_a = la[idx_a].mean(axis=1)
                boot_b = lb[idx_b].mean(axis=1)
                stats[start : start + size] = (boot_b - boot_a) / boot_a
    stats = stats[np.isfinite(stats)]
    if stats.size < 10:
        return float("nan"), float("nan")
    count = stats.size
    try:
        less = np.count_nonzero(stats < point)
        equal = np.count_nonzero(stats == point)
        proportion = (less + 0.5 * equal) / count
        proportion = min(
            max(proportion, 1.0 / (2.0 * count)), 1.0 - 1.0 / (2.0 * count)
        )
        bias = _ndtri(proportion)
        jack = _jackknife(xa, xb, log=log)
        jack = jack[np.isfinite(jack)]
        if jack.size >= 2:
            deltas = jack.mean() - jack
            denom = float(np.sum(deltas**2))
            acceleration = (
                float(np.sum(deltas**3)) / (6.0 * denom**1.5) if denom > 0.0 else 0.0
            )
        else:
            acceleration = 0.0
        z_low = _ndtri(alpha / 2.0)
        z_high = _ndtri(1.0 - alpha / 2.0)

        def _level(z):
            adjusted = bias + (bias + z) / (1.0 - acceleration * (bias + z))
            return _norm_cdf(adjusted)

        low_level, high_level = _level(z_low), _level(z_high)
        if not 0.0 < low_level < high_level < 1.0:
            low_level, high_level = alpha / 2.0, 1.0 - alpha / 2.0
        low, high = np.quantile(stats, [low_level, high_level])
    except (TypeError, ValueError, OverflowError, ZeroDivisionError):
        low, high = np.quantile(stats, [alpha / 2.0, 1.0 - alpha / 2.0])
    try:
        if log:
            point_pct = (math.exp(point) - 1.0) * 100.0
            low_pct = (math.exp(float(low)) - 1.0) * 100.0
            high_pct = (math.exp(float(high)) - 1.0) * 100.0
        else:
            point_pct = point * 100.0
            low_pct = float(low) * 100.0
            high_pct = float(high) * 100.0
    except (TypeError, ValueError, OverflowError):
        return float("nan"), float("nan")
    if not all(math.isfinite(v) for v in (point_pct, low_pct, high_pct)):
        return float("nan"), float("nan")
    low_pct = min(low_pct, point_pct)
    high_pct = max(high_pct, point_pct)
    return (low_pct, high_pct) if low_pct <= high_pct else (high_pct, low_pct)


def _adjust_pvalues(values, method="holm"):
    method = str(method or "none").lower()
    try:
        array = np.asarray(values, dtype=float)
    except (TypeError, ValueError):
        return list(values)
    adjusted = np.full(array.shape, np.nan, dtype=float)
    finite = np.flatnonzero(np.isfinite(array))
    if finite.size == 0 or method == "none":
        adjusted[finite] = array[finite]
        return adjusted.tolist()
    order = finite[np.argsort(array[finite], kind="stable")]
    count = order.size
    if method == "bh":
        running = 1.0
        for position in range(count - 1, -1, -1):
            index = order[position]
            value = min(1.0, float(array[index]) * count / (position + 1.0))
            running = min(running, value)
            adjusted[index] = running
    else:
        running = 0.0
        for position, index in enumerate(order):
            value = min(1.0, float(array[index]) * (count - position))
            running = max(running, value)
            adjusted[index] = running
    return adjusted.tolist()


def _resolve_on(df, on=None):
    if on is None:
        on = _cfg.perfconfig_list("compare", "on")
    on = split_spec(expand_aliases(on))
    rec = df.reset_index() if isinstance(df.index, pd.MultiIndex) else df
    return [c for c in on if c in rec.columns]


def _resolve_baseline(variants, baseline=None):
    labels = sorted(str(v) for v in variants)
    if not labels:
        raise ValueError("no variants found in data")
    if baseline is None:
        return labels[0]
    want = str(baseline)
    if want in variants:
        return want
    try:
        cands = [v for v in variants if Path(str(v)).name == Path(want).name]
    except Exception:
        cands = []
    if len(cands) == 1:
        return cands[0]
    stripped = [v for v in variants if _strip_run_id(str(v)) == want]
    if len(stripped) == 1:
        return stripped[0]
    raise ValueError(f"baseline {baseline!r} not found; available: {', '.join(labels)}")


def _can_compare(a, b):
    try:
        return _clean(a).size >= _MIN_SAMPLES and _clean(b).size >= _MIN_SAMPLES
    except Exception:
        return False


def _data_columns(df, exclude=()):
    try:
        cols = _data_columns_all(df)
    except Exception:
        return []
    skip = set(exclude or ())
    return [c for c in cols if c not in skip]


def _config_columns(df, exclude=()):
    try:
        cols = [c for c in df.columns if str(c).startswith(_CONFIG_PREFIX)]
    except Exception:
        return []
    skip = set(exclude or ())
    return [c for c in cols if c not in skip]


def _param_columns(df, exclude=()):
    return [*_config_columns(df, exclude), *_data_columns(df, exclude)]


def _hashable_data_value(value):
    if isinstance(value, (list, tuple)):
        try:
            return tuple(_hashable_data_value(v) for v in value)
        except Exception:
            return str(value)
    if isinstance(value, dict):
        try:
            return tuple(
                sorted((str(k), _hashable_data_value(v)) for k, v in value.items())
            )
        except Exception:
            return str(value)
    if isinstance(value, np.ndarray):
        try:
            return tuple(_hashable_data_value(v) for v in value.tolist())
        except Exception:
            return str(value)
    try:
        if value is None:
            return _MISSING_SENTINEL
    except Exception:
        pass
    try:
        if pd.isna(value):
            return _MISSING_SENTINEL
    except Exception:
        pass
    try:
        hash(value)
        return value
    except TypeError:
        return str(value)
    except Exception:
        return str(value)


def _stratified_groups(base_df, frame_df, data_cols, min_n=_MIN_SAMPLES):
    if not data_cols:
        return []
    try:
        cols = [c for c in data_cols if c in base_df.columns and c in frame_df.columns]
    except Exception:
        return []
    if not cols:
        return []
    try:
        base_keys = {}
        frame_keys = {}
        for col in cols:
            try:
                base_keys[col] = base_df[col].map(_hashable_data_value)
            except Exception:  # pragma: no cover
                try:
                    base_keys[col] = base_df[col].astype(str)
                except Exception:
                    return []
            try:
                frame_keys[col] = frame_df[col].map(_hashable_data_value)
            except Exception:  # pragma: no cover
                try:
                    frame_keys[col] = frame_df[col].astype(str)
                except Exception:
                    return []
    except Exception:
        return []
    try:
        base_tuples = list(zip(*[base_keys[c].tolist() for c in cols]))
        frame_tuples = list(zip(*[frame_keys[c].tolist() for c in cols]))
    except Exception:
        return []
    if not base_tuples or not frame_tuples:
        return []
    try:
        base_set = set(base_tuples)
        frame_set = set(frame_tuples)
    except Exception:
        return []
    if len(base_set) <= 1 and len(frame_set) <= 1:
        return []
    common = base_set & frame_set
    if not common:
        return []
    try:
        base_index = {}
        for i, key in enumerate(base_tuples):
            base_index.setdefault(key, []).append(i)
        frame_index = {}
        for i, key in enumerate(frame_tuples):
            frame_index.setdefault(key, []).append(i)
    except Exception:
        return []
    try:
        base_rows = base_df.reset_index(drop=True)
        frame_rows = frame_df.reset_index(drop=True)
    except Exception:
        return []
    out = []
    try:
        ordered = sorted(common)
    except Exception:
        ordered = sorted(common, key=repr)
    for key in ordered:
        try:
            b_ilocs = base_index.get(key, [])
            f_ilocs = frame_index.get(key, [])
            if len(b_ilocs) < min_n or len(f_ilocs) < min_n:
                continue
            b_sub = base_rows.iloc[b_ilocs]
            f_sub = frame_rows.iloc[f_ilocs]
            try:
                first = b_sub.iloc[0]
                data_vals = {c: first[c] for c in cols}
            except Exception:  # pragma: no cover
                try:
                    first = f_sub.iloc[0]
                    data_vals = {c: first[c] for c in cols}
                except Exception:
                    continue
            out.append((data_vals, b_sub, f_sub))
        except Exception:
            continue
    return out
