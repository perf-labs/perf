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

import contextlib
import functools
import math
import os
import re
import select
import shutil
import sys
import termios
import threading
import time
from fnmatch import fnmatchcase
from importlib import import_module
from importlib.util import find_spec
from pathlib import Path

import angr
import matplotlib as mpl
import numpy as np
import pandas as pd
from matplotlib import rcsetup
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.collections import LineCollection
from matplotlib.legend import Legend
from matplotlib.patches import Polygon, Rectangle
from matplotlib.path import Path as _MplPath
from mpl_ascii.parsing import figure
from mpl_ascii.rendering.canvas import AsciiCanvas
from mpl_ascii.rendering.canvas_manager import FigureCanvasAscii

from . import cfg as _cfg, cmp as _cmp, data as _data
from .arch import arch as get_arch
from .bench import (
    config_param_columns,
    data_param_columns,
    data_param_value,
)
from .cfg import _config_backend, _config_flag, normalize_config
from .core import _split_groups, _text, serialized

_add_flat = _cfg._add_flat
_dict_entries = _cfg._dict_entries
_flatten_config = _cfg._flatten_config
_has_dict = _cfg._has_dict

_CHART = {
    "ecdf": lambda df, e, **k: _dist(df, e, sns.ecdfplot, complementary=False, **k),
    "point": lambda df, e, **k: _cat(df, e, sns.pointplot, **k),
    "scatter": lambda df, e, **k: _xy(df, e, sns.scatterplot, **k),
    "line": lambda df, e, **k: _xy(df, e, sns.lineplot, **k),
    "hist": lambda df, e, **k: _dist(df, e, sns.histplot, element="step", **k),
    "bar": lambda df, e, **k: _cat(df, e, sns.barplot, **k),
    "box": lambda df, e, **k: _cat(df, e, sns.boxplot, **k),
    "boxen": lambda df, e, **k: _cat(df, e, sns.boxenplot, **k),
    "rug": lambda df, e, **k: _dist(df, e, sns.rugplot, **k),
    "kde": lambda df, e, **k: _dist(df, e, sns.kdeplot, **k),
    "violin": lambda df, e, **k: _cat(df, e, sns.violinplot, **k),
    "strip": lambda df, e, **k: _cat(df, e, sns.stripplot, **k),
    "swarm": lambda df, e, **k: _cat(df, e, sns.swarmplot, **k),
    "cfg": lambda df, e, **k: _draw_flow(plt.gca(), _flow_for(df)),
}


def _chart_help():
    metric = ", ".join(sorted(name for name in _CHART if name != "cfg"))
    return "\n".join(
        (
            "available plot types:",
            "  auto: picks cfg for analyze/disassembly data, line with -x, "
            "ecdf otherwise",
            "  cfg: requires address, size, and assembly columns, or an ELF binary",
            f"  {metric}:",
            "    requires a metric column (e.g. cycles, duration_time) or -e EXPR",
            "combine types with '+' (same axes), ',' (same row, separate axes),",
            "repeated -t (new rows); e.g. -t ecdf+hist,bar -t line",
        )
    )


def _normalize_chart_name(name):
    try:
        text = str(name).strip()
    except Exception:
        return ""
    if not text:
        return ""
    return text.lower()


def _split_overlay_names(text):
    out = []
    for part in str(text).split("+"):
        name = _normalize_chart_name(part)
        if name:
            out.append(name)
    return out


def _split_row_string(row_text):
    cols = []
    for col_part in str(row_text).split(","):
        if not col_part.strip():
            continue
        overlay = _split_overlay_names(col_part)
        if overlay:
            cols.append(overlay)
    return cols


def _default_type_rows(default=("ecdf",)):
    try:
        names = [_normalize_chart_name(n) for n in default]
        names = [n for n in names if n]
    except Exception:
        names = ["ecdf"]
    if not names:
        names = ["ecdf"]
    return [[names]]


def _split_type_rows(value, default=("ecdf",)):

    def _expand_str_rows(text):
        rows = []
        for row_part in str(text).split(";"):
            if not row_part.strip():
                continue
            cols = _split_row_string(row_part)
            if cols:
                rows.append(cols)
        return rows

    if value is None:
        return _default_type_rows(default)
    if isinstance(value, str):
        rows = _expand_str_rows(value)
        return rows or _default_type_rows(default)
    if isinstance(value, (list, tuple)):
        if len(value) == 0:
            return _default_type_rows(default)
        try:
            is_three = True
            for row in value:
                if not isinstance(row, (list, tuple)):
                    is_three = False
                    break
                for col in row:
                    if not isinstance(col, (list, tuple)):
                        is_three = False
                        break
                if not is_three:
                    break
            if is_three:
                rows = []
                for row in value:
                    cols = []
                    for col in row:
                        overlay = []
                        for name in col:
                            if name is None:
                                continue
                            if isinstance(name, str) and "+" in name:
                                overlay.extend(_split_overlay_names(name))
                            else:
                                norm = _normalize_chart_name(name)
                                if norm:
                                    overlay.append(norm)
                        if overlay:
                            cols.append(overlay)
                    if cols:
                        rows.append(cols)
                return rows or _default_type_rows(default)
        except Exception:
            pass
        rows = []
        for item in value:
            if item is None:
                continue
            if isinstance(item, (list, tuple)):
                has_semi = any(
                    isinstance(c, str) and ";" in c for c in item if c is not None
                )
                if has_semi:
                    parts = []
                    for col_spec in item:
                        if col_spec is None:
                            continue
                        if isinstance(col_spec, (list, tuple)):
                            names = []
                            for n in col_spec:
                                if n is None:
                                    continue
                                norm = _normalize_chart_name(n)
                                if norm:
                                    names.append(norm)
                            if names:
                                parts.append("+".join(names))
                        else:
                            parts.append(str(col_spec))
                    for row_part in ",".join(parts).split(";"):
                        if not row_part.strip():
                            continue
                        cols = _split_row_string(row_part)
                        if cols:
                            rows.append(cols)
                    continue
                cols = []
                for col_spec in item:
                    if col_spec is None:
                        continue
                    if isinstance(col_spec, (list, tuple)):
                        overlay = []
                        for n in col_spec:
                            if n is None:
                                continue
                            if isinstance(n, str) and "+" in n:
                                overlay.extend(_split_overlay_names(n))
                            else:
                                norm = _normalize_chart_name(n)
                                if norm:
                                    overlay.append(norm)
                        if overlay:
                            cols.append(overlay)
                    elif isinstance(col_spec, str):
                        if "," in col_spec:
                            for col_part in col_spec.split(","):
                                if not col_part.strip():
                                    continue
                                overlay = _split_overlay_names(col_part)
                                if overlay:
                                    cols.append(overlay)
                        else:
                            overlay = _split_overlay_names(col_spec)
                            if overlay:
                                cols.append(overlay)
                    else:
                        norm = _normalize_chart_name(col_spec)
                        if norm:
                            cols.append([norm])
                if cols:
                    rows.append(cols)
            elif isinstance(item, str):
                rows.extend(_expand_str_rows(item))
            else:
                norm = _normalize_chart_name(item)
                if norm:
                    rows.append([[[norm]][0]])
        return rows or _default_type_rows(default)
    norm = _normalize_chart_name(value)
    if norm:
        return [[[norm]]]
    return _default_type_rows(default)


def _expand_type_rows(type_rows, df, xaxis=None):
    out_rows = []
    for row in type_rows:
        out_cols = []
        for overlay in row:
            inferred = None
            names = []
            for name in overlay:
                if str(name).strip().lower() == "auto":
                    if inferred is None:
                        inferred = _auto_types(df, xaxis)
                    names.extend(inferred)
                else:
                    names.append(name)
            if names:
                out_cols.append(names)
        if out_cols:
            out_rows.append(out_cols)
    return out_rows


def _has_auto_rows(type_rows):
    def _iter(value):
        if isinstance(value, (list, tuple)):
            for item in value:
                yield from _iter(item)
        elif isinstance(value, str):
            yield value.strip().lower()
        elif value is not None:
            try:
                yield str(value).strip().lower()
            except Exception:
                return

    try:
        return any(name == "auto" for name in _iter(type_rows))
    except Exception:
        return False


def _flow_only_rows(type_rows):
    try:
        if not type_rows:
            return False
        overlays = []
        if isinstance(type_rows, (list, tuple)) and type_rows:
            first = type_rows[0]
            if isinstance(first, str):
                overlays.append(list(type_rows))
            elif isinstance(first, (list, tuple)) and first:
                inner = first[0]
                if isinstance(inner, (list, tuple)):
                    for row in type_rows:
                        for col in row or []:
                            overlays.append(list(col or []))
                else:
                    for group in type_rows:
                        overlays.append(list(group or []))
            else:
                return False
        else:
            return False
        if not overlays:
            return False

        def _norm(names):
            out = []
            for name in names or []:
                try:
                    text = str(name).strip().lower()
                except Exception:
                    continue
                if text:
                    out.append(text)
            return out

        return bool(overlays) and all(
            overlay and set(_norm(overlay)) == {"cfg"} for overlay in overlays
        )
    except Exception:
        return False


def _type_rows_label(type_rows):
    row_names = []
    for row in type_rows or []:
        col_names = ["+".join(col) for col in row]
        row_names.append(",".join(col_names))
    return "_".join(n for n in row_names if n)


def _resolve_metric_path(output, type_rows):
    base = Path(str(output))
    if base.suffix.lower() in _IMAGE_EXTS:
        return base
    name = _type_rows_label(type_rows) or "plot"
    return base / f"{name}.png"


def _resolve_flow_path(output, type_rows):
    if output is None:
        return None
    base = Path(str(output))
    if base.suffix.lower() not in _IMAGE_EXTS:
        return output
    has_metric = any(
        any(str(name).strip().lower() != "cfg" for name in overlay)
        for row in type_rows
        for overlay in row
    )
    if not has_metric:
        return output
    return base.with_name(f"{base.stem}_cfg{base.suffix}")


def _grid_for_explicit(nrows, ncols, output_path):
    if nrows <= 0 or ncols <= 0:
        return 1, 1, *_figsize()
    cell = _figsize() if nrows == 1 and ncols == 1 else _CHART_CELL_IN
    avail = _available_inches(output_path)
    if avail is None:
        if nrows == 1 and ncols == 1:
            return 1, 1, *cell
        avail = _MAX_FIGURE_IN
    cw, ch = cell
    try:
        avail_w, avail_h = avail
        need = max(ncols * cw / avail_w, nrows * ch / avail_h)
    except Exception:
        return nrows, ncols, cw, ch
    scale = need if need > 1 else 1.0
    return nrows, ncols, cw / scale, ch / scale


_PLOT = {
    "figure.figsize": (10, 5),
    "axes.spines.top": False,
    "axes.spines.right": False,
    "grid.color": "gray",
    "grid.alpha": 0.5,
    "grid.linestyle": "--",
    "axes.grid": True,
}
_GROUPBY = ("file", "name", "mode", "data.*")
_ERRORBAR_CHARTS = {"line", "bar", "point"}
_ERRORBAR_CAPS = 0.1
_LINE_ERR_CAPS = 3
_BAR_DOT_SIZE = 20
_TERMINAL_CELL_W = 7.0
_TERMINAL_CELL_H = 14.0
_SCREEN_MARGIN = 0.92
_CHART_CELL_IN = (5.0, 4.0)
_MAX_FIGURE_IN = (16.0, 12.0)
_FLOW_FONT_SIZE = 9.0
_FLOW_EDGE_FONT_SIZE = 7.5
_FLOW_CHAR_WIDTH = 5.5
_FLOW_LINE_HEIGHT = 11.0
_FLOW_PAD_X = 14.0
_FLOW_PAD_Y = 8.0
_IMAGE_EXTS = {".png", ".pdf", ".svg", ".jpg", ".jpeg", ".tif", ".tiff", ".webp"}
_BEHAVIOR = ("logx", "logy")
_FLOW_NODE_STYLES = {
    "entry": {"face": "#d6f5df", "edge": "#15803d"},
    "branch": {"face": "#ffe6c7", "edge": "#d97706"},
    "return": {"face": "#ffd6d6", "edge": "#c0392b"},
    "exit": {"face": "#e9d5ff", "edge": "#7e22ce"},
    "block": {"face": "#dbeafe", "edge": "#2563eb"},
}
_FLOW_EDGE_STYLES = {
    "fallthrough": {"color": "#6b7280", "style": "-", "width": 0.8},
    "jump": {"color": "#2563eb", "style": "-", "width": 0.9},
    "conditional": {"color": "#d97706", "style": "--", "width": 1.0},
    "unconditional": {"color": "#dc2626", "style": "-", "width": 1.1},
    "call": {"color": "#7c3aed", "style": ":", "width": 1.0},
    "return": {"color": "#b91c1c", "style": ":", "width": 1.0},
    "syscall": {"color": "#0891b2", "style": ":", "width": 1.0},
}
_FLOW_EDGE_PRIORITY = {
    "fallthrough": 0,
    "syscall": 1,
    "jump": 2,
    "conditional": 3,
    "unconditional": 4,
    "call": 5,
    "return": 6,
}
_FLOW_MODES = frozenset(
    {
        "static",
        "emulated",
        "dynamic",
        "emu",
        "cfgemulated",
        "cfg-emulated",
        "cfg_emulated",
    }
)
_SIXEL_MODULES = ("matplotlib-backend-sixel", "matplotlib_backend_sixel")
_BACKEND_ALIASES = {
    "ascii": "module://mpl_ascii",
    "sixel": "module://matplotlib-backend-sixel",
}
_WINDOW_BACKEND_MODULES = {
    "qtagg": ("PyQt6", "PySide6", "PyQt5", "PySide2"),
    "tkagg": ("tkinter",),
    "gtk4agg": ("gi",),
    "gtk3agg": ("gi",),
    "wxagg": ("wx",),
}
_BACKEND_AUTO = ("", "auto", "default")
_DA1_RE = re.compile(rb"\x1b\[\?([0-9;]*)c")
_UNSET = object()
_PLOT_LOCK = threading.RLock()
_serialized = serialized(_PLOT_LOCK)


class PlotConfig:
    def __init__(self):
        self._params = {}

    def __call__(self, *args, **kwargs):
        return plot(*args, **kwargs)

    @property
    def config(self):
        with _PLOT_LOCK:
            return dict(self._params)

    @config.setter
    def config(self, value):
        with _PLOT_LOCK:
            self._params = _plot_cfg(value)


def flow_graph(source, mode="static"):
    if isinstance(source, dict) and "nodes" in source:
        return source
    if isinstance(source, pd.DataFrame):
        return _flow_from_frame(source)
    return _flow_from_binary(source, _flow_mode({"cfg": mode}))


def ensure_group(df, groupby=None):
    df = df.copy()
    df, keys = _resolve_group_keys(df, groupby)
    if not keys:
        return df, None
    if len(keys) == 1:
        col = keys[0]
        try:
            df[col] = _group_series(df[col])
        except Exception:
            pass
        return df, col
    label = "/".join(keys)
    if label not in df.columns:
        try:
            ngroups = 1
            for key in keys:
                try:
                    ngroups *= max(1, int(df[key].nunique(dropna=False)))
                except Exception:
                    ngroups = 0
                    break
                if ngroups > 100000:
                    break
            if ngroups and ngroups <= 10000 and len(df) > ngroups * 5:
                try:
                    grouped = df.groupby(keys, dropna=False, observed=True)
                    ordered_keys = list(grouped.groups.keys())
                    if ordered_keys and not isinstance(ordered_keys[0], tuple):
                        ordered_keys = [(k,) for k in ordered_keys]
                    ordered_labels = []
                    for gk in ordered_keys:
                        parts = []
                        for value in gk:
                            try:
                                parts.append(_text(value))
                            except Exception:
                                parts.append("")
                        parts = [p for p in parts if p]
                        ordered_labels.append("/".join(parts))
                    codes = grouped.ngroup()
                    df[label] = (
                        pd.Series(codes.to_numpy(), index=df.index)
                        .map(dict(enumerate(ordered_labels)))
                        .fillna("")
                        .astype(str)
                    )
                    return df, label
                except Exception:
                    pass
        except Exception:
            pass
        try:
            cleaned = [_group_series(df[k]) for k in keys]
            first = cleaned[0].astype(str)
            rest = [c.astype(str) for c in cleaned[1:]]
            df[label] = first.str.cat(rest, sep="/")
            try:
                df[label] = df[label].str.strip("/")
                try:
                    if bool(df[label].str.contains("//").any()):
                        df[label] = (
                            df[label].str.replace(r"/+", "/", regex=True).str.strip("/")
                        )
                except Exception:
                    pass
            except Exception:  # pragma: no cover
                try:
                    df[label] = (
                        df[label].str.replace(r"/+", "/", regex=True).str.strip("/")
                    )
                except Exception:
                    pass
            try:
                empty = df[label].str.strip().str.strip("/")
                mask = empty == ""
                if bool(mask.any()):
                    df.loc[mask, label] = ""
            except Exception:
                pass
        except Exception:
            try:
                parts = [_group_series(df[k]).to_numpy(dtype=str) for k in keys]
                df[label] = [
                    "/".join(s for s in row if s and s not in ("nan", "None"))
                    for row in zip(*parts)
                ]
            except Exception:
                try:
                    df[label] = df[keys].astype(str).agg("/".join, axis=1)
                except Exception:
                    df[label] = ""
    return df, label


def _auto_types(df, xaxis=None):
    attrs = getattr(df, "attrs", {}) or {}
    if attrs.get("flow_graph") or attrs.get("cfg"):
        return ["cfg"]
    try:
        columns = {str(column) for column in df.columns}
    except Exception:
        columns = set()
    if _has_flow_columns(df):
        return ["cfg"]
    if xaxis and str(xaxis) in columns:
        try:
            if int(df[str(xaxis)].nunique(dropna=True)) > 1:
                return ["line"]
        except Exception:
            pass
    return ["ecdf"]


@_serialized
def plot(
    df,
    type=None,
    event=None,
    xaxis=None,
    yaxis=None,
    groupby=None,
    config=None,
    output=None,
    filter=None,
):
    if filter:
        df = _data.query(df, filter)
    if type is None:
        type = "auto"
    requested_backend = _config_backend(config)
    backend = _ensure_backend(requested_backend)
    auto_backend = requested_backend is None or str(
        requested_backend
    ).strip().lower() in (_BACKEND_AUTO)
    if auto_backend and output is not None:
        backend = _ensure_backend("Agg")
    if auto_backend and output is None and _is_agg_backend(backend):
        if _module_available("mpl_ascii"):
            backend = _ensure_backend("ascii")
    ascii_backend = _is_ascii_backend(backend)
    logx, logy = _plot_options(config)
    type_rows = _expand_type_rows(_split_type_rows(type, ["ecdf"]), df, xaxis)
    for row in type_rows:
        for overlay in row:
            for name in overlay:
                if name not in _CHART:
                    raise KeyError(f"unknown chart {name!r}\n{_chart_help()}")
                if name == "cfg" and len(overlay) != 1:
                    raise ValueError(
                        "cfg cannot be combined with other chart types on the "
                        f"same axes: {'+'.join(overlay)!r}\n{_chart_help()}"
                    )
    saved = []
    cfg_overlays = [overlay for row in type_rows for overlay in row if "cfg" in overlay]
    if cfg_overlays:
        flow_output = _resolve_flow_path(output, type_rows)
        saved = _plot_flow_groups(df, cfg_overlays, flow_output, config, ascii_backend)
        type_rows = [
            [col for col in row if "cfg" not in col]
            for row in type_rows
            if [col for col in row if "cfg" not in col]
        ]
        type_rows = [row for row in type_rows if row]
        if not type_rows:
            return saved
    if event is None and "duration_time" not in df.columns:
        try:
            fallback = _cmp.metric_columns(df)
            if fallback:
                event = [[c] for c in fallback]
        except Exception:
            pass
    event_groups = _split_groups(event, ["duration_time"])
    missing = [e for row in event_groups for e in row if e not in df.columns]
    if missing:
        raise KeyError(f"event(s) not found in data: {', '.join(missing)}")
    df, sample_keys = _resolve_group_keys(df, groupby)
    df = _sample_rows(df, sample_keys, _sample_cap(type_rows))
    if xaxis is not None:
        _xaxis(df, xaxis)
        try:
            df = _materialize_axis(df, xaxis)
            if isinstance(xaxis, str) and xaxis in df.columns:
                df = df.sort_values(xaxis, kind="stable").reset_index(drop=True)
        except Exception:
            pass
    if yaxis is not None:
        _yaxis(df, yaxis)
        try:
            df = _materialize_axis(df, yaxis)
        except Exception:
            pass
    df, label = ensure_group(df, groupby)
    duration_label = _duration_axis_label(df)
    if duration_label is not None:
        try:
            df = df.copy()
            if "duration_time" in df.columns:
                df["duration_time"] = _duration_ns_values(df)
            if "duration_time/operations" in df.columns:
                df["duration_time/operations"] = _duration_per_op_ns_values(df)
        except Exception:
            duration_label = None
    hue_order, palette = _shared_palette(df, label)
    metric_path = (
        _resolve_metric_path(output, type_rows) if output is not None else None
    )
    nrows = len(type_rows)
    ncols = max((len(row) * len(event_groups) for row in type_rows), default=0)
    if nrows == 0 or ncols == 0:
        return saved
    rows, cols, cell_w, cell_h = _grid_for_explicit(nrows, ncols, metric_path)
    fig, axes = plt.subplots(rows, cols, squeeze=False)
    fig.set_size_inches(cols * cell_w, rows * cell_h)
    flat = [ax for row in axes for ax in row]
    secondaries = []
    for row_idx, type_row in enumerate(type_rows):
        pairs = []
        for type_overlay in type_row:
            for event_overlay in event_groups:
                pairs.append((type_overlay, event_overlay))
        for col_idx in range(cols):
            ax = axes[row_idx][col_idx]
            if col_idx >= len(pairs):
                ax.set_visible(False)
                continue
            type_overlay, event_overlay = pairs[col_idx]
            plt.sca(ax)
            secondary = _ecdf_axis(ax) if _needs_ecdf_axis(type_overlay) else None
            if secondary is not None:
                secondaries.append(secondary)
            ys = [_yaxis(df, yaxis, ev) for ev in event_overlay]
            for y, ev in zip(ys, event_overlay):
                for name in type_overlay:
                    use_secondary = secondary is not None and name == "ecdf"
                    target = secondary if use_secondary else ax
                    call_kw = dict(_extra_for_event(df, label, hue_order, palette, ev))
                    call_kw["ax"] = target
                    if name in _ERRORBAR_CHARTS:
                        call_kw.setdefault("errorbar", _nonnegative_sd)
                        if name in ("bar", "point"):
                            call_kw.setdefault("capsize", _ERRORBAR_CAPS)
                        elif name == "line":
                            call_kw.setdefault("err_style", "bars")
                            if "marker" not in call_kw and "markers" not in call_kw:
                                call_kw["marker"] = "o"
                            err_kws = dict(call_kw.get("err_kws") or {})
                            err_kws.setdefault("capsize", _LINE_ERR_CAPS)
                            call_kw["err_kws"] = err_kws
                    if xaxis is not None and "x" not in call_kw:
                        call_kw["x"] = xaxis
                    _CHART[name](df, y, group=label, **call_kw)
                if "bar" in type_overlay:
                    _bar_mean_dots(ax)
            _style_axes(ax)
            _apply_duration_label(ax, ys, duration_label)
            if logx:
                ax.set_xscale("log")
            if logy:
                ax.set_yscale("log")
            if isinstance(xaxis, str) and any(
                name in ("line", "scatter") for name in type_overlay
            ):
                try:
                    ax.set_xlabel(xaxis)
                except Exception:
                    pass
    if ascii_backend:
        for ax in secondaries:
            _ascii_log_axes(ax, update_axis=False)
        for ax in flat:
            _ascii_log_axes(ax)
    entries = _legend_entries(flat + secondaries) if ascii_backend else None
    if ascii_backend:
        _ascii_legend_frames()
        _ascii_prepare(fig)
    nleg = _single_legend(
        fig,
        flat + secondaries,
        hue_order,
        prefer_below=rows > 1,
        entries=entries,
    )
    if not nleg:
        fig.tight_layout()
    res = _show_or_save(fig, metric_path)
    if res is not None:
        saved.append(res)
    return saved


def _flow_mode(config):
    value = None
    if isinstance(config, dict):
        value = config.get("cfg")
        if value is None:
            value = config.get("cfg.mode")
        if isinstance(value, dict):
            value = value.get("mode") or value.get("backend")
    elif config is not None:
        value = getattr(config, "cfg", None)
    text = str(value or "static").strip().lower()
    return "emulated" if text in _FLOW_MODES and text != "static" else "static"


def _empty_flow(name=""):
    return {"nodes": [], "edges": [], "entry": None, "name": name}


def _asm_parts(asm):
    text = str(asm or "").strip().lstrip("| ").strip()
    parts = text.split(None, 1)
    if not parts:
        return "", ""
    return parts[0].strip().lower(), (parts[1].strip() if len(parts) > 1 else "")


def _is_branch(mnemonic):
    return bool(get_arch().is_branch(mnemonic))


def _is_unconditional_jump(mnemonic):
    return bool(get_arch().is_unconditional_jump(mnemonic))


def _is_terminator(mnemonic):
    return bool(get_arch().is_terminator(mnemonic))


def _is_return(mnemonic):
    return bool(get_arch().is_return_mnemonic(mnemonic))


def _branch_target(mnemonic, operand):
    if not _is_branch(mnemonic):
        return None
    return get_arch().branch_target(mnemonic, operand)


def _node_kind(address, last_mnemonic, has_branch, entry):
    if address == entry:
        return "entry"
    if _is_return(last_mnemonic):
        return "return"
    if _is_terminator(last_mnemonic):
        return "exit"
    if has_branch:
        return "branch"
    return "block"


def _edge_kind(mnemonic, fallthrough=False):
    if fallthrough:
        return "fallthrough"
    if _is_unconditional_jump(mnemonic):
        return "unconditional"
    if _is_branch(mnemonic):
        return "conditional"
    return "jump"


def _add_edge(edges, source, target, kind):
    current = edges.get((source, target))
    if current is None or _FLOW_EDGE_PRIORITY.get(kind, 0) >= _FLOW_EDGE_PRIORITY.get(
        current, 0
    ):
        edges[(source, target)] = kind


_ASM_COLUMNS = ("assembly", ".intel_syntax", ".att_syntax", "disassembly", "text")


def _asm_column(df):
    return _first_col(df, *_ASM_COLUMNS)


def _flow_columns(df):
    return (
        _first_col(df, "address", "ip", "addr"),
        _first_col(df, "size"),
        _asm_column(df),
    )


def _has_flow_columns(df):
    try:
        return all(column is not None for column in _flow_columns(df))
    except Exception:
        return False


def _missing_flow_columns(df):
    try:
        address, size, assembly = _flow_columns(df)
    except Exception:
        return []
    return [
        name
        for name, column in (
            ("address", address),
            ("size", size),
            ("assembly", assembly),
        )
        if column is None
    ]


def _looks_like_analyze_rows(df):
    try:
        columns = {str(column) for column in df.columns}
    except Exception:
        return False
    if _asm_column(df) is not None:
        return True
    return any(column in columns for column in ("index", "address", "encoding", "size"))


def _flow_from_frame(df):
    if not isinstance(df, pd.DataFrame) or df.empty:
        return _empty_flow()
    addr_col = _first_col(df, "address", "ip", "addr")
    size_col = _first_col(df, "size")
    asm_col = _asm_column(df)
    if addr_col is None or size_col is None or asm_col is None:
        return _empty_flow()
    records = {}
    try:
        addr_vals = df[addr_col].tolist()
        size_vals = df[size_col].tolist()
        asm_vals = df[asm_col].tolist()
    except Exception:
        return _empty_flow()
    for addr_raw, size_raw, asm_raw in zip(addr_vals, size_vals, asm_vals):
        try:
            addr = int(addr_raw, 0) if isinstance(addr_raw, str) else int(addr_raw)
            size = int(size_raw)
        except (TypeError, ValueError):
            continue
        if addr in records:
            continue
        records[addr] = {
            "address": addr,
            "size": max(0, size),
            "asm": str(asm_raw),
        }
    items = list(records.values())
    if not items:
        return _empty_flow()
    for record in items:
        mnemonic, operand = _asm_parts(record["asm"])
        record["target"] = _branch_target(mnemonic, operand)
    items.sort(key=lambda record: record["address"])
    addresses = {record["address"] for record in items}
    index = {record["address"]: i for i, record in enumerate(items)}
    leaders = {items[0]["address"]}
    for i, record in enumerate(items):
        if i > 0:
            previous = items[i - 1]
            if previous["size"] and (
                record["address"] != previous["address"] + previous["size"]
            ):
                leaders.add(record["address"])
        mnemonic, operand = _asm_parts(record["asm"])
        target = record.get("target")
        if target in addresses:
            record["target"] = target
            leaders.add(target)
        if _is_branch(mnemonic) or _is_terminator(mnemonic):
            if i + 1 < len(items):
                leaders.add(items[i + 1]["address"])

    blocks = []
    current = []
    for record in items:
        if current and (
            record["address"] in leaders
            or _is_branch(_asm_parts(current[-1]["asm"])[0])
            or _is_terminator(_asm_parts(current[-1]["asm"])[0])
        ):
            blocks.append(current)
            current = []
        current.append(record)
    if current:
        blocks.append(current)

    entry = items[0]["address"]
    block_of = {}
    nodes = []
    for block in blocks:
        start = block[0]["address"]
        for record in block:
            block_of[record["address"]] = start
        lines = [f"0x{start:x}"]
        lines.extend(record["asm"] for record in block)
        mnemonics = [_asm_parts(record["asm"])[0] for record in block]
        nodes.append(
            {
                "id": start,
                "address": start,
                "size": sum(max(1, record["size"]) for record in block),
                "kind": _node_kind(
                    start,
                    mnemonics[-1],
                    any(_is_branch(name) for name in mnemonics),
                    entry,
                ),
                "label": "\n".join(line for line in lines if line),
                "lines": lines,
            }
        )

    edges = {}

    def _fallthrough(record):
        i = index.get(record["address"])
        if i is None or i + 1 >= len(items):
            return None
        nxt = items[i + 1]
        if record["size"] and nxt["address"] != record["address"] + record["size"]:
            return None
        return block_of.get(nxt["address"])

    for block in blocks:
        start = block[0]["address"]
        last = block[-1]
        mnemonic, operand = _asm_parts(last["asm"])
        target = last.get("target", _branch_target(mnemonic, operand))
        target_block = block_of.get(target) if target is not None else None
        if target_block is not None:
            _add_edge(
                edges,
                start,
                target_block,
                _edge_kind(mnemonic),
            )
        if _is_unconditional_jump(mnemonic):
            continue
        if _is_branch(mnemonic) or not _is_terminator(mnemonic):
            fall = _fallthrough(last)
            if fall is not None and fall != start:
                _add_edge(edges, start, fall, "fallthrough")

    return {
        "nodes": nodes,
        "edges": [
            {"source": source, "target": target, "kind": kind}
            for (source, target), kind in sorted(edges.items())
        ],
        "entry": entry,
        "name": "",
    }


def _flow_from_binary(path, mode="static"):

    project = angr.Project(str(path), auto_load_libs=False)
    text = str(mode).strip().lower()
    if text in _FLOW_MODES and text != "static":
        cfg = project.analyses.CFGEmulated(keep_state=True)
    else:
        cfg = project.analyses.CFGFast(normalize=True)
    graph = cfg.graph
    try:
        main = project.loader.main_object
        low = int(getattr(main, "min_addr", 0) or 0)
        high = int(getattr(main, "max_addr", 0) or 0)
    except Exception:
        low = high = 0
    entry = int(getattr(project, "entry", 0) or 0)
    selected = {}
    for node in graph.nodes():
        try:
            addr = int(node.addr)
            size = int(getattr(node, "size", 0) or 0)
        except (TypeError, ValueError):
            continue
        if high > low and not low <= addr < high:
            continue
        lines = [f"0x{addr:x}"]
        name = str(getattr(node, "name", "") or "")
        if name:
            lines.append(name)
        block = getattr(node, "block", None)
        try:
            insns = list(getattr(getattr(block, "capstone", None), "insns", ()) or ())
        except Exception:
            insns = []
        for insn in insns:
            asm_text = f"{insn.mnemonic} {insn.op_str}".strip()
            lines.append(asm_text)
        last = str(insns[-1].mnemonic) if insns else ""
        selected[addr] = {
            "id": addr,
            "address": addr,
            "size": max(0, size),
            "kind": _node_kind(
                addr,
                last,
                any(_is_branch(str(insn.mnemonic)) for insn in insns),
                entry,
            ),
            "label": "\n".join(line for line in lines if line),
            "lines": lines,
            "last": last,
        }
    if not selected:
        for node in graph.nodes():
            try:
                addr = int(node.addr)
            except (TypeError, ValueError):
                continue
            selected[addr] = {
                "id": addr,
                "address": addr,
                "size": int(getattr(node, "size", 0) or 0),
                "kind": _node_kind(addr, "", False, entry),
                "label": f"0x{addr:x}",
                "lines": [f"0x{addr:x}"],
                "last": "",
            }
    ids = sorted(selected)[:300]
    keep = set(ids)
    edges = {}
    try:
        graph_edges = list(graph.edges(data=True))
    except Exception:
        try:
            graph_edges = [(a, b, {}) for a, b in graph.edges()]
        except Exception:
            graph_edges = []
    for source, target, data in graph_edges:
        try:
            source_addr, target_addr = int(source.addr), int(target.addr)
        except (AttributeError, TypeError, ValueError):
            continue
        if source_addr in keep and target_addr in keep:
            jumpkind = str((data or {}).get("jumpkind", "") or "")
            if jumpkind == "Ijk_Call":
                kind = "call"
            elif jumpkind == "Ijk_Ret":
                kind = "return"
            elif jumpkind == "Ijk_FakeRet":
                kind = "fallthrough"
            elif jumpkind.startswith("Ijk_Sys"):
                kind = "syscall"
            else:
                kind = _edge_kind(selected[source_addr].get("last", ""))
            _add_edge(edges, source_addr, target_addr, kind)
    if entry not in keep:
        entry = ids[0] if ids else None
    return {
        "nodes": [selected[addr] for addr in ids],
        "edges": [
            {"source": source, "target": target, "kind": kind}
            for (source, target), kind in sorted(edges.items())
        ],
        "entry": entry,
        "name": os.path.basename(str(path)),
    }


def _flow_for(df, config=None):
    attrs = getattr(df, "attrs", {}) or {}
    graph = attrs.get("flow_graph") or attrs.get("cfg")
    if isinstance(graph, dict) and graph.get("nodes"):
        return graph
    return _flow_from_frame(df)


def _flow_node_text(node):
    lines = [str(line) for line in node.get("lines") or ()]
    if not lines:
        lines = str(node.get("label") or "").splitlines() or [""]
    address = node.get("address")
    if address is None:
        return (lines[0], lines[1:]) if lines else ("", [])
    try:
        header = f"0x{int(address):x}"
    except (TypeError, ValueError):
        header = str(address)
    body = lines
    if body and body[0].strip() == header:
        body = body[1:]
    return header, body


def _flow_ascii_text(graph):
    nodes = list((graph or {}).get("nodes") or ())
    if not nodes:
        return "no control flow data\n"
    headers = {}
    for node in nodes:
        header, _body = _flow_node_text(node)
        headers[str(node.get("id"))] = header
    outgoing = {}
    for edge in (graph or {}).get("edges") or ():
        outgoing.setdefault(str(edge.get("source")), []).append(edge)
    blocks = []
    for node in nodes:
        header, body = _flow_node_text(node)
        lines = [header]
        lines.extend(f"  {line}" for line in body)
        edges = outgoing.get(str(node.get("id")), [])
        has_conditional = any(str(edge.get("kind")) == "conditional" for edge in edges)
        for index, edge in enumerate(edges):
            branch = "└─" if index == len(edges) - 1 else "├─"
            kind = str(edge.get("kind") or "")
            label = ""
            if kind == "conditional":
                label = "T "
            elif kind == "fallthrough" and has_conditional:
                label = "F "
            elif kind not in ("", "jump", "fallthrough"):
                label = f"{kind} "
            target = headers.get(str(edge.get("target")), str(edge.get("target")))
            lines.append(f"  {branch}{label}→ {target}")
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks) + "\n"


@contextlib.contextmanager
def _quiet_stderr():
    try:
        null = os.open(os.devnull, os.O_WRONLY)
        saved = os.dup(2)
        os.dup2(null, 2)
    except OSError:
        yield
        return
    try:
        yield
    finally:
        try:
            os.dup2(saved, 2)
        finally:
            os.close(saved)
            os.close(null)


def _flow_agraph(graph):
    from pygraphviz import AGraph

    with _quiet_stderr():
        ag = AGraph(string=_flow_dot_source(graph))
        ag.layout(prog="dot")
    return ag


def _flow_attr(attributes, name, default=""):
    try:
        value = attributes.get(name)
    except Exception:
        value = None
    if value is None or value == "":
        return default
    return str(value)


def _flow_number(value, default=0.0):
    try:
        return float(str(value).strip())
    except (TypeError, ValueError):
        return default


def _flow_point(value):
    try:
        x, y = str(value).split(",", 1)
        return float(x), float(y)
    except (TypeError, ValueError):
        return 0.0, 0.0


def _flow_label_lines(value):
    text = str(value or "")
    lines = []
    current = []
    index = 0
    while index < len(text):
        char = text[index]
        if char == "\\" and index + 1 < len(text):
            nxt = text[index + 1]
            if nxt in ("l", "n", "r"):
                lines.append("".join(current))
                current = []
                index += 2
                continue
            if nxt in ("\\", '"'):
                current.append(nxt)
                index += 2
                continue
        current.append(char)
        index += 1
    lines.append("".join(current))
    while lines and not lines[-1]:
        lines.pop()
    return lines or [str(value or "")]


def _flow_bounds(ag):
    values = []
    for part in _flow_attr(ag.graph_attr, "bb", "0,0,0,0").replace(" ", ",").split(","):
        try:
            values.append(float(part))
        except ValueError:
            values.append(0.0)
    while len(values) < 4:
        values.append(0.0)
    return values[:4]


def _flow_scale(ag):
    min_x, min_y, max_x, max_y = _flow_bounds(ag)
    width = max(1.0, max_x - min_x)
    height = max(1.0, max_y - min_y)
    scale = max(1.0, 8.0 * 72.0 / width, 4.0 * 72.0 / height)
    scale = min(scale, 32.0 * 72.0 / width, 40.0 * 72.0 / height)
    return max(0.01, scale)


def _flow_arrow(ax, start, end, color, scale):

    dx = end[0] - start[0]
    dy = end[1] - start[1]
    length = math.hypot(dx, dy)
    if length <= 1e-9:
        return
    ux, uy = dx / length, dy / length
    size = 5.0 * scale
    half = 2.5 * scale
    base = (end[0] - ux * size, end[1] - uy * size)
    px, py = -uy, ux
    ax.add_patch(
        Polygon(
            [
                end,
                (base[0] + px * half, base[1] + py * half),
                (base[0] - px * half, base[1] - py * half),
            ],
            closed=True,
            facecolor=color,
            edgecolor=color,
            linewidth=0,
            zorder=2,
        )
    )


def _is_dark_figure(fig):
    try:
        red, green, blue, _alpha = mpl.colors.to_rgba(fig.get_facecolor())
    except Exception:
        return False
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue < 0.5


def _is_sixel_backend(backend):
    return "sixel" in str(backend or "").lower()


def _flow_box(node):
    header, body = _flow_node_text(node)
    lines = [header, *body] or [""]
    width = max(
        48.0,
        max(len(str(line)) for line in lines) * _FLOW_CHAR_WIDTH + _FLOW_PAD_X,
    )
    height = max(
        20.0,
        len(lines) * _FLOW_LINE_HEIGHT + _FLOW_PAD_Y,
    )
    return lines, width, height


def _flow_box_point(box, toward):
    x, y, width, height = box
    dx = toward[0] - x
    dy = toward[1] - y
    if not dx and not dy:
        return x, y
    scale = min(
        (width / 2.0) / abs(dx) if dx else math.inf,
        (height / 2.0) / abs(dy) if dy else math.inf,
    )
    return x + dx * scale, y + dy * scale


def _flow_back_edges(order, adjacency):
    color = {}
    back = set()
    for start in order:
        if color.get(start):
            continue
        color[start] = 1
        stack = [(start, 0)]
        while stack:
            node, index = stack[-1]
            targets = adjacency.get(node, ())
            if index < len(targets):
                stack[-1] = (node, index + 1)
                target = targets[index]
                state = color.get(target, 0)
                if state == 1:
                    back.add((node, target))
                elif state == 0:
                    color[target] = 1
                    stack.append((target, 0))
            else:
                color[node] = 2
                stack.pop()
    return back


def _flow_display_layout(graph):
    nodes = list((graph or {}).get("nodes") or ())
    order = [str(node.get("id")) for node in nodes]
    by_id = {str(node.get("id")): node for node in nodes}
    boxes = {}
    for node_id in order:
        lines, width, height = _flow_box(by_id[node_id])
        boxes[node_id] = {"lines": lines, "width": width, "height": height}
    edges = []
    adjacency = {}
    for edge in (graph or {}).get("edges") or ():
        source = str(edge.get("source"))
        target = str(edge.get("target"))
        if source not in by_id or target not in by_id:
            continue
        edges.append((source, target, str(edge.get("kind") or "jump")))
        adjacency.setdefault(source, []).append(target)
    back = _flow_back_edges(order, adjacency)
    outgoing = {}
    indegree = {node_id: 0 for node_id in order}
    for source, target, _kind in edges:
        if (source, target) in back:
            continue
        outgoing.setdefault(source, []).append(target)
        indegree[target] += 1
    queue = [node_id for node_id in order if indegree[node_id] == 0]
    ranks = {node_id: 0 for node_id in order}
    while queue:
        source = queue.pop(0)
        for target in outgoing.get(source, ()):
            ranks[target] = max(ranks[target], ranks[source] + 1)
            indegree[target] -= 1
            if indegree[target] == 0:
                queue.append(target)
    rows = {}
    for node_id in order:
        rows.setdefault(ranks[node_id], []).append(node_id)
    gap_x = 14.0
    gap_y = 18.0
    positions = {}
    previous_center = 0.0
    previous_height = 0.0
    for index, rank in enumerate(sorted(rows)):
        row = rows[rank]
        row_width = sum(boxes[node_id]["width"] for node_id in row)
        row_width += gap_x * max(0, len(row) - 1)
        height = max(boxes[node_id]["height"] for node_id in row)
        if index == 0:
            center = 0.0
        else:
            center = previous_center - previous_height / 2.0 - gap_y - height / 2.0
        x = -row_width / 2.0
        for node_id in row:
            width = boxes[node_id]["width"]
            positions[node_id] = (
                x + width / 2.0,
                center,
                width,
                boxes[node_id]["height"],
            )
            x += width + gap_x
        previous_center = center
        previous_height = height
    left_base = (
        min(x - width / 2.0 for x, _y, width, _h in positions.values()) - 12.0
        if positions
        else -12.0
    )
    right_base = (
        max(x + width / 2.0 for x, _y, width, _h in positions.values()) + 12.0
        if positions
        else 12.0
    )
    lane = {"left": 0, "right": 0}
    routed = []
    for source, target, kind in edges:
        source_box = positions[source]
        target_box = positions[target]
        source_rank = ranks[source]
        target_rank = ranks[target]
        if source == target:
            lane["right"] += 1
            lane_x = right_base + lane["right"] * 6.0
            start = (source_box[0] + source_box[2] / 2.0, source_box[1] + 3.0)
            end = (source_box[0] + source_box[2] / 2.0, source_box[1] - 3.0)
            route = [start, (lane_x, start[1]), (lane_x, end[1]), end]
        elif target_rank <= source_rank:
            lane["left"] += 1
            lane_x = left_base - lane["left"] * 6.0
            start = (source_box[0] - source_box[2] / 2.0, source_box[1])
            end = (target_box[0] - target_box[2] / 2.0, target_box[1])
            route = [start, (lane_x, start[1]), (lane_x, end[1]), end]
        elif target_rank > source_rank + 1:
            lane["right"] += 1
            lane_x = right_base + lane["right"] * 6.0
            start = (source_box[0] + source_box[2] / 2.0, source_box[1])
            end = (target_box[0] + target_box[2] / 2.0, target_box[1])
            route = [start, (lane_x, start[1]), (lane_x, end[1]), end]
        else:
            start = _flow_box_point(source_box, target_box[:2])
            end = _flow_box_point(target_box, source_box[:2])
            route = [start, end]
        routed.append((route, kind, source, target))
    return boxes, positions, routed


def _flow_route_midpoint(route):
    if not route:
        return 0.0, 0.0
    if len(route) == 2:
        return (
            (route[0][0] + route[1][0]) / 2.0,
            (route[0][1] + route[1][1]) / 2.0,
        )
    index = len(route) // 2
    first, second = route[index - 1], route[index]
    return (first[0] + second[0]) / 2.0, (first[1] + second[1]) / 2.0


def _draw_flow(ax, graph):
    graph = graph or _empty_flow()
    nodes = list(graph.get("nodes") or [])
    if not nodes:
        ax.text(
            0.5,
            0.5,
            "no control flow data",
            ha="center",
            va="center",
            transform=ax.transAxes,
        )
        ax.set_axis_off()
        return graph

    try:
        boxes, positions, routed = _flow_display_layout(graph)
    except Exception:
        boxes, positions, routed = {}, {}, []
    if not positions:
        ax.text(
            0.5,
            0.5,
            "cannot render control flow graph",
            ha="center",
            va="center",
            transform=ax.transAxes,
        )
        ax.set_axis_off()
        return graph
    dark = _is_dark_figure(ax.figure)
    sixel = _is_sixel_backend(plt.get_backend())
    xs = []
    ys = []
    for x, y, width, height in positions.values():
        xs.extend((x - width / 2.0, x + width / 2.0))
        ys.extend((y - height / 2.0, y + height / 2.0))
    for route, _kind, _source, _target in routed:
        xs.extend(point[0] for point in route)
        ys.extend(point[1] for point in route)
    min_x, max_x = min(xs), max(xs)
    min_y, max_y = min(ys), max(ys)
    width_pt = max(1.0, max_x - min_x)
    height_pt = max(1.0, max_y - min_y)
    scale = 1.0
    if sixel:
        available = _available_inches(None)
        if available is not None:
            scale = min(
                scale,
                available[0] * 72.0 / width_pt,
                available[1] * 72.0 / height_pt,
            )
        scale = max(0.05, scale)

    def point(value):
        return value[0] * scale, value[1] * scale

    outgoing = {}
    for edge in graph.get("edges") or ():
        outgoing.setdefault(str(edge.get("source")), []).append(
            str(edge.get("kind") or "jump")
        )
    for route, kind, source, _target in routed:
        style = _FLOW_EDGE_STYLES.get(kind, _FLOW_EDGE_STYLES["jump"])
        color = style["color"]
        points = [point(value) for value in route]
        ax.plot(
            [value[0] for value in points],
            [value[1] for value in points],
            color=color,
            linestyle=style["style"],
            linewidth=style["width"],
            solid_capstyle="round",
            zorder=1,
        )
        if len(points) >= 2:
            _flow_arrow(ax, points[-2], points[-1], color, max(0.5, scale))
        label = ""
        if kind == "conditional":
            label = "T"
        elif kind == "fallthrough" and "conditional" in outgoing.get(source, ()):
            label = "F"
        if label:
            lx, ly = point(_flow_route_midpoint(route))
            ax.text(
                lx,
                ly,
                label,
                ha="center",
                va="center",
                fontsize=max(4.0, _FLOW_EDGE_FONT_SIZE * scale),
                family="monospace",
                color="#ffffff" if dark else color,
                zorder=3,
            )
    for node in graph.get("nodes") or ():
        node_id = str(node.get("id"))
        if node_id not in positions:
            continue
        x, y, width, height = positions[node_id]
        x, y = point((x, y))
        width *= scale
        height *= scale
        lines = boxes[node_id]["lines"]
        style = _FLOW_NODE_STYLES.get(
            str(node.get("kind") or "block"), _FLOW_NODE_STYLES["block"]
        )
        face = "#000000" if dark else style["face"]
        edge_color = style["edge"]
        text_color = "#ffffff" if dark else "#111827"
        font = max(4.0, _FLOW_FONT_SIZE * scale)
        line_height = max(4.0, _FLOW_LINE_HEIGHT * scale)
        ax.add_patch(
            Rectangle(
                (x - width / 2.0, y - height / 2.0),
                width,
                height,
                linewidth=0.8,
                edgecolor=edge_color,
                facecolor=face,
                zorder=2,
            )
        )
        start = y + height / 2.0 - line_height / 2.0
        for index, line in enumerate(lines):
            ax.text(
                x,
                start - index * line_height,
                line,
                ha="center",
                va="center",
                fontsize=font,
                family="monospace",
                fontweight="bold" if index == 0 else "normal",
                color=text_color,
                zorder=4,
            )
    padding = max(2.0, 4.0 * scale)
    ax.set_xlim(min_x * scale - padding, max_x * scale + padding)
    ax.set_ylim(min_y * scale - padding, max_y * scale + padding)
    ax.set_aspect("equal", adjustable="box")
    ax.set_axis_off()
    try:
        graph_width = width_pt * scale / 72.0 + 2.0 * padding / 72.0
        graph_height = height_pt * scale / 72.0 + 2.0 * padding / 72.0
        if sixel:
            width = max(0.5, graph_width)
            height = max(0.5, graph_height)
            available = _available_inches(None)
            if available is not None:
                fit = min(1.0, available[0] / width, available[1] / height)
                width *= fit
                height *= fit
        else:
            width = max(1.0, graph_width)
            height = max(1.0, graph_height)
        ax.figure.set_size_inches(width, height)
        ax.figure.subplots_adjust(left=0, right=1, bottom=0, top=1)
    except Exception:
        pass
    return graph


def _dot_text(value):
    return (
        str(value or "")
        .replace("\\", "\\\\")
        .replace("\r", "")
        .replace("\n", "\\l")
        .replace('"', '\\"')
    )


def _dot_label(lines):
    lines = list(lines)
    while lines and not str(lines[-1]).strip():
        lines.pop()
    return "\\l".join(_dot_text(line) for line in lines)


def _flow_dot(graph):
    from pygraphviz import AGraph

    graph = graph or _empty_flow()
    nodes = list(graph.get("nodes") or [])
    edges = list(graph.get("edges") or [])
    dot = AGraph(directed=True, strict=False, name="cfg")
    dot.graph_attr.update(
        rankdir="TB",
        splines="ortho",
        nodesep="0.14",
        ranksep="0.24",
        bgcolor="white",
        pad="0.05",
    )
    dot.node_attr.update(
        shape="box",
        style="filled",
        fontname="monospace",
        fontsize="8",
        margin="0.03,0.015",
        penwidth="0.7",
    )
    dot.edge_attr.update(fontname="monospace", fontsize="7", arrowsize="0.45")
    if not nodes:
        dot.add_node(
            "empty",
            label="no control flow data",
            shape="plaintext",
            style="",
            fontcolor="#6b7280",
        )
        return dot
    ids = {node.get("id"): f"n{index}" for index, node in enumerate(nodes)}
    outgoing = {}
    for edge in edges:
        outgoing.setdefault(edge.get("source"), []).append(edge.get("kind"))
    for node in nodes:
        node_id = node.get("id")
        if node_id not in ids:
            continue
        header, body = _flow_node_text(node)
        style = _FLOW_NODE_STYLES.get(
            str(node.get("kind") or "block"), _FLOW_NODE_STYLES["block"]
        )
        dot.add_node(
            ids[node_id],
            label=_dot_label([header, *body]),
            fillcolor=style["face"],
            color=style["edge"],
            fontcolor="#111827",
        )
    for edge in edges:
        source, target = edge.get("source"), edge.get("target")
        if source not in ids or target not in ids:
            continue
        kind = str(edge.get("kind") or "jump")
        style = _FLOW_EDGE_STYLES.get(kind, _FLOW_EDGE_STYLES["jump"])
        style_name = {"-": "solid", "--": "dashed", ":": "dotted"}.get(
            style["style"], style["style"]
        )
        label = None
        if kind == "conditional":
            label = "T"
        elif kind == "fallthrough" and "conditional" in outgoing.get(source, ()):
            label = "F"
        attributes = {
            "color": style["color"],
            "style": style_name,
            "penwidth": str(style["width"]),
        }
        if label is not None:
            attributes["label"] = label
        dot.add_edge(ids[source], ids[target], **attributes)
    return dot


def _flow_dot_source(graph):
    return _flow_dot(graph).string()


def _flow_render_bytes(graph, fmt):
    from pygraphviz import AGraph

    with _quiet_stderr():
        ag = AGraph(string=_flow_dot_source(graph))
        ag.layout(prog="dot")
        return bytes(ag.draw(format=fmt, prog="dot"))


def _flow_render_dot(graph, output_path):

    path = Path(str(output_path))
    path.parent.mkdir(parents=True, exist_ok=True)
    suffix = path.suffix.lower()
    if suffix in (".dot", ".gv"):
        path.write_text(f"{_flow_dot_source(graph)}\n", encoding="utf-8")
        return str(path)
    formats = {
        ".jpeg": "jpg",
        ".jpg": "jpg",
        ".tif": "tiff",
        ".tiff": "tiff",
        ".svg": "svg",
        ".pdf": "pdf",
        ".png": "png",
        ".webp": "webp",
        ".gif": "gif",
        ".bmp": "bmp",
    }
    fmt = formats.get(suffix, suffix.lstrip(".") or "png")
    path.write_bytes(_flow_render_bytes(graph, fmt))
    return str(path)


def _show_flow(graph):
    fig, ax = plt.subplots()
    try:
        if _is_window_backend(plt.get_backend()):
            fig.canvas.manager.show()
    except Exception:
        pass
    _draw_flow(ax, graph)
    try:
        fig.canvas.draw_idle()
    except Exception:
        pass
    _show_or_save(fig, None)


def _plot_flow_groups(df, type_groups, output, config, ascii_backend):

    paths = [None] * len(type_groups)
    if output is not None:
        base = Path(str(output))
        if len(type_groups) == 1 and (
            base.suffix.lower() in _IMAGE_EXTS
            or base.suffix.lower() in (".txt", ".dot", ".gv")
        ):
            paths = [base]
        else:
            paths = _resolve_plot_paths(output, type_groups)
    graph = _flow_for(df, config)
    try:
        nodes = list((graph or {}).get("nodes") or [])
    except Exception:
        nodes = []
    if not nodes and isinstance(df, pd.DataFrame) and not df.empty:
        if not _has_flow_columns(df):
            raise ValueError(
                "no control flow data: cfg needs address, size, and assembly "
                "columns (use the default `perf analyze` columns)\n"
                f"{_chart_help()}"
            )
    saved = []
    ascii_text = None
    for output_path in paths:
        if output_path is None:
            if ascii_backend:
                if ascii_text is None:
                    ascii_text = _flow_ascii_text(graph)
                print(ascii_text, end="", flush=True)
            else:
                _show_flow(graph)
            continue
        suffix = Path(str(output_path)).suffix.lower()
        if suffix in (".dot", ".gv"):
            saved.append(_flow_render_dot(graph, output_path))
            continue
        if ascii_backend and suffix not in _IMAGE_EXTS:
            if ascii_text is None:
                ascii_text = _flow_ascii_text(graph)
            path = Path(str(output_path))
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(ascii_text, encoding="utf-8")
            saved.append(str(path))
            continue
        saved.append(_flow_render_dot(graph, output_path))
    return saved


def _sample_cap(type_groups):
    def _collect(value):
        if isinstance(value, (list, tuple)):
            for item in value or []:
                yield from _collect(item)
        elif isinstance(value, str):
            yield value.strip().lower()
        elif value is not None:
            try:
                yield str(value).strip().lower()
            except Exception:
                return

    flat_types = set(_collect(type_groups))
    if "swarm" in flat_types:
        return 1000
    if "strip" in flat_types:
        return 2000
    if flat_types & {"violin", "box", "boxen"}:
        return 5000
    return 10000


def _sample_rows(df, keys, cap):
    if len(df) <= cap:
        return df
    try:
        if keys:
            try:
                ngroups = max(1, int(df.groupby(keys, dropna=False).ngroups))
            except Exception:
                ngroups = 1
            if ngroups > cap:
                return df.sample(n=cap, random_state=0).reset_index(drop=True)
            quota = max(1, cap // ngroups)
            parts = []
            for _, part in df.groupby(keys, dropna=False):
                if len(part) > quota:
                    part = part.sample(n=quota, random_state=0)
                parts.append(part)
            out = pd.concat(parts, ignore_index=True)
            if len(out) > cap:
                out = out.sample(n=cap, random_state=0).reset_index(drop=True)
            return out
        return df.sample(n=cap, random_state=0).reset_index(drop=True)
    except Exception:
        try:
            return df.sample(n=cap, random_state=0).reset_index(drop=True)
        except Exception:
            return df


class _LazyModule:
    def __init__(self, name):
        self._name = name

    def __getattr__(self, attr):
        return getattr(import_module(self._name), attr)


def _nonnegative_sd(values):

    try:
        arr = np.asarray(values, dtype=float)
    except Exception:
        return (0.0, 0.0)
    try:
        arr = arr[np.isfinite(arr)]
    except Exception:
        return (0.0, 0.0)
    if arr.size == 0:
        return (0.0, 0.0)
    mean = float(arr.mean())
    sd = float(arr.std(ddof=1)) if arr.size > 1 else 0.0
    if sd != sd:
        sd = 0.0
    return (max(0.0, mean - sd), mean + sd)


def _group_series(s):
    try:
        try:
            has_na = bool(s.isna().any())
        except Exception:
            has_na = False
        if not has_na:
            try:
                uniq = pd.unique(s)
                needs_blank = False
                for value in uniq:
                    try:
                        text = str(value)
                    except Exception:
                        continue
                    if text.strip().lower() in ("", "nan", "none", "nat"):
                        needs_blank = True
                        break
                if not needs_blank:
                    return s.astype(str)
            except Exception:
                pass
        text = s.astype(str)
        mask = text.str.strip().str.lower().isin(("", "nan", "none", "nat"))
        try:
            na = s.isna()
            mask = mask | na
        except Exception:
            pass
        return text.mask(mask, "")
    except Exception:
        return s


def _plot_cfg(config=None):
    flat, style = _split_config(config)
    params = dict(_PLOT)
    params.update(flat)
    if style:
        plt.style.use(style)
    _set_rcparams(params)
    if style is not None:
        params["style"] = style
    return params


def _plot_options(config=None):
    flat, style = _split_config(config)
    if style:
        plt.style.use(style)
    _set_rcparams(flat)
    return _config_flag(config, "logx"), _config_flag(config, "logy")


def _split_config(config):
    if config is None:
        flat = {}
    elif isinstance(config, dict):
        flat = normalize_config(config)
    else:
        flat = normalize_config(vars(config))
    style = flat.pop("style", None)
    flat.pop("backend", None)
    flat.pop("cfg", None)
    flat.pop("cfg.mode", None)
    flat.pop("cfg.backend", None)
    for key in _BEHAVIOR:
        flat.pop(key, None)
    return flat, style


def _set_rcparams(params):
    for key, value in params.items():
        if key == "figure.figsize" and isinstance(value, (list, tuple)):
            value = tuple(value)
            params[key] = value
        plt.rcParams[key] = value
    return params


def _flatten_list(value):
    while isinstance(value, (list, tuple)) and len(value) == 1:
        value = value[0]
    return value


def _first_col(df, *candidates):
    for c in candidates:
        if c in df.columns:
            return c
    return None


def _data_reg_name(col):
    if not isinstance(col, str) or not col.startswith("data."):
        return None
    rest = col[len("data.") :]
    if rest.startswith(("regs.", "mem.", "memory.")):
        return None
    try:
        int(str(rest).strip(), 0)
    except (TypeError, ValueError):
        return rest
    return None


def _canonical_data_col(col):
    rest = _data_reg_name(col)
    if rest is None:
        return col
    return f"data.{get_arch().canonical_data_reg(rest)}"


def _alias_data_columns(df):
    out = {}
    arch = get_arch()
    for col in list(getattr(df, "columns", [])):
        rest = _data_reg_name(col)
        if rest is None:
            continue
        try:
            keys = set(arch.data_reg_keys(rest))
        except Exception:
            keys = set()
        canon = arch.canonical_data_reg(rest)
        keys.add(f"data.{canon}")
        try:
            alias = arch.arg_alias(canon)
        except Exception:
            alias = None
        if alias:
            keys.add(f"data.{alias}")
            keys.add(f"data.{str(alias).lower()}")
        for k in keys:
            if k and k not in df.columns and k not in out:
                try:
                    out[k] = df[col]
                except Exception:
                    pass
    return out


def _resolve_x_series(df, x, axis="x"):
    if x is None:
        return None
    if isinstance(x, str) and x in df.columns:
        return df[x]
    if isinstance(x, str):
        try:
            canon_x = _canonical_data_col(x)
        except Exception:
            canon_x = x
        if canon_x != x and canon_x in df.columns:
            s = df[canon_x]
            try:
                s = s.rename(x)
            except Exception:
                pass
            return s
        if x.startswith("data."):
            try:
                for col in list(df.columns):
                    try:
                        if _canonical_data_col(col) == canon_x:
                            s = df[col]
                            try:
                                s = s.rename(x)
                            except Exception:
                                pass
                            return s
                    except Exception:
                        continue
            except Exception:
                pass
            try:
                aliases = _alias_data_columns(df)
                if x in aliases:
                    return aliases[x]
                if canon_x in aliases:
                    return aliases[canon_x]
            except Exception:
                pass
        try:
            attrs = getattr(df, "attrs", {}) or {}
            if x == "data" or x.startswith("data."):
                try:
                    cols = data_param_columns(attrs.get("data"))
                except Exception:
                    cols = {}
                if x in cols:
                    return pd.Series(
                        [_flatten_list(cols[x])] * len(df), index=df.index, name=x
                    )
                try:
                    v = data_param_value(attrs.get("data"), x)
                except Exception:
                    v = None
                if v is not None:
                    return pd.Series([v] * len(df), index=df.index, name=x)
            if x.startswith("config."):
                try:
                    cols = config_param_columns(attrs.get("config"))
                except Exception:
                    cols = {}
                if x in cols:
                    return pd.Series(
                        [_flatten_list(cols[x])] * len(df), index=df.index, name=x
                    )
        except Exception:
            pass
        try:
            vals = df.eval(x, engine="python")
            try:
                vals = pd.Series(vals, index=df.index, name=x)
            except Exception:
                pass
            return vals
        except Exception:
            pass
    raise KeyError(f"{axis} column not found in data: {x!r}")


def _xaxis(df, x=None):
    if x is not None:
        try:
            series = _resolve_x_series(df, x)
        except KeyError:
            raise
        if series is not None:
            return series
    col = _first_col(df, "time")
    if col is not None:
        return df[col]
    if df.index.name:
        return df.index
    return range(len(df))


def _yaxis(df, y=None, event=None):
    if y is None:
        return event
    _resolve_x_series(df, y, "y")
    return y


def _materialize_axis(df, name):
    if not isinstance(name, str) or name in df.columns:
        return df
    series = _resolve_x_series(df, name)
    if series is None:
        return df
    df = df.copy()
    df[name] = pd.Series(list(series), index=df.index, name=name).values
    return df


def _resolve_group_keys(df, groupby=None):
    if groupby is None:
        groupby = list(_GROUPBY)
    if isinstance(groupby, str):
        groupby = [k.strip() for k in groupby.split(",") if k.strip()]
    index_names = list(df.index.names or [])
    available = list(df.columns)
    available += [n for n in index_names if n is not None and n not in df.columns]
    expanded = []
    for key in groupby:
        if isinstance(key, str) and any(w in key for w in ("*", "?")):
            for name in available:
                if name not in expanded and fnmatchcase(str(name), key):
                    expanded.append(name)
            continue
        if key not in expanded:
            expanded.append(key)
    groupby = expanded
    index_set = set(index_names)
    if any(k in index_set and k not in df.columns for k in groupby):
        df = df.reset_index()
    keys = [c for c in groupby if c in df.columns]
    return df, keys


def _default_group(df, group):
    if group is _UNSET:
        _, group = ensure_group(df)
        if group is None:
            group = "name" if "name" in df.columns else None
    return group


def _hue_kw(group, palette, hue_order, **kw):
    if group is not None:
        kw.setdefault("hue", group)
        if palette is not None:
            kw.setdefault("palette", palette)
        if hue_order is not None:
            kw.setdefault("hue_order", hue_order)
    return kw


def _dist(df, event, fn, group=_UNSET, palette=None, hue_order=None, **kw):
    kw.pop("x", None)
    group = _default_group(df, group)
    return fn(data=df, x=event, **_hue_kw(group, palette, hue_order, **kw))


def _cat(df, event, fn, group=_UNSET, palette=None, hue_order=None, **kw):
    kw.pop("x", None)
    group = _default_group(df, group)
    if group is None:
        return fn(data=df, y=event, **kw)
    kw.setdefault("legend", True)
    if hue_order is not None:
        kw.setdefault("order", hue_order)
    out = fn(data=df, x=group, y=event, **_hue_kw(group, palette, hue_order, **kw))
    try:
        ax = plt.gca()
        try:
            handles, labels = ax.get_legend_handles_labels()
        except Exception:
            handles, labels = [], []
        if ax.get_legend() is not None or (handles and labels):
            try:
                ax.set_xlabel("")
            except Exception:
                pass
            try:
                ax.tick_params(labelbottom=False)
            except Exception:
                pass
            try:
                ax.set_xticks([])
            except Exception:
                pass
    except Exception:
        pass
    return out


def _xy(df, event, fn, group=_UNSET, palette=None, hue_order=None, x=None, **kw):
    group = _default_group(df, group)
    return fn(
        data=df, x=_xaxis(df, x), y=event, **_hue_kw(group, palette, hue_order, **kw)
    )


def _shared_palette(df, label):
    if label is None or label not in df.columns:
        return None, None
    hue_order = list(pd.unique(df[label].astype(str)))
    if not hue_order:
        return None, None
    n = len(hue_order)
    if n <= 10:
        colors = sns.color_palette("colorblind", n_colors=n)
    else:
        colors = sns.color_palette("husl", n_colors=n)
    return hue_order, dict(zip(hue_order, colors))


def _available_inches(output_path):
    if output_path is not None:
        return None
    if not sys.stdout.isatty():
        return None
    try:
        dpi = float(plt.rcParams.get("figure.dpi", 100.0))
    except Exception:
        dpi = 100.0
    try:
        cols, lines = os.get_terminal_size()
    except Exception:
        return None
    if cols <= 0 or lines <= 0:
        return None
    return (
        cols * _TERMINAL_CELL_W / dpi * _SCREEN_MARGIN,
        lines * _TERMINAL_CELL_H / dpi * _SCREEN_MARGIN,
    )


def _figsize():
    try:
        fs = plt.rcParams.get("figure.figsize")
        if not fs or len(fs) < 2:
            fs = _PLOT.get("figure.figsize", (10, 5))
        w, h = float(fs[0]), float(fs[1])
    except Exception:
        w, h = _PLOT.get("figure.figsize", (10, 5))
    if not w > 0 or not h > 0:
        w, h = _PLOT.get("figure.figsize", (10, 5))
    return w, h


def _grid_rows_cols(n, avail_w, avail_h, cell):
    cw, ch = cell
    best = (math.inf, n, 1)
    for ncols in range(1, n + 1):
        nrows = math.ceil(n / ncols)
        need = max(ncols * cw / avail_w, nrows * ch / avail_h)
        if need < best[0]:
            best = (need, nrows, ncols)
    need, nrows, ncols = best
    if need > 1:
        scale = need
    else:
        scale = 1.0
    return nrows, ncols, cw / scale, ch / scale


def _grid_for(n, output_path):
    if n == 1:
        cell = _figsize()
    else:
        cell = _CHART_CELL_IN
    avail = _available_inches(output_path)
    if avail is not None:
        return _grid_rows_cols(n, *avail, cell)
    if n == 1:
        return 1, 1, *cell
    return _grid_rows_cols(n, *_MAX_FIGURE_IN, cell)


def _visible_order(df, label, hue_order, event):
    if label is None or label not in df.columns:
        return None
    if hue_order is None:
        return None
    if event not in df.columns:
        return []
    try:
        present = set(df.loc[df[event].notna(), label].astype(str).tolist())
    except Exception:
        return list(hue_order)
    return [h for h in hue_order if str(h) in present]


def _extra_for_event(df, label, hue_order, palette, event):
    ho = _visible_order(df, label, hue_order, event)
    if ho is not None and len(ho) == 0:
        ho = hue_order
    if palette is not None and ho is not None:
        try:
            present = set(ho)
            pal = {k: v for k, v in palette.items() if k in present}
        except Exception:
            pal = palette
    else:
        pal = palette
    extra = {}
    if ho is not None:
        extra["hue_order"] = ho
    if pal is not None:
        extra["palette"] = pal
    return extra


def _numeric_column(df, name):
    try:
        if name not in df.columns:
            return None
        return pd.to_numeric(df[name], errors="coerce")
    except Exception:
        return None


def _duration_axis_label(df):
    try:
        cols = list(df.columns)
    except Exception:
        return None
    try:
        per_thread = False
        if "threads" in df.columns:
            vals = _numeric_column(df, "threads")
            if vals is not None:
                vals = vals.dropna()
                per_thread = bool(len(vals) and bool((vals != 1).any()))
    except Exception:
        per_thread = False
    suffix = "/threads" if per_thread else ""
    if "duration_time" not in cols:
        if "duration_time/operations" in cols:
            return f"duration_time[ns]/operations{suffix}"
        return None
    if "operations" not in cols:
        return f"duration_time[ns]{suffix}"
    try:
        vals = _numeric_column(df, "operations")
        if vals is not None:
            vals = vals.dropna()
            if len(vals) and bool((vals != 1).any()):
                return f"duration_time[ns]/operations{suffix}"
    except Exception:
        pass
    return f"duration_time[ns]{suffix}"


def _duration_ns_values(df):
    vals = _numeric_column(df, "duration_time")
    if vals is None:
        return vals
    try:
        ops = _numeric_column(df, "operations")
    except Exception:
        ops = None
    try:
        threads = _numeric_column(df, "threads")
    except Exception:
        threads = None
    try:
        vals = vals.copy()
        if ops is not None and bool(ops.notna().any()):
            mask = ops.notna() & (ops != 0)
            vals[mask] = vals[mask] / ops[mask]
            vals[~mask] = float("nan")
        if threads is not None and bool(threads.notna().any()):
            tmask = threads.notna() & (threads != 0)
            vals[tmask] = vals[tmask] / threads[tmask]
            vals[~tmask] = float("nan")
    except Exception:
        pass
    return vals


def _duration_per_op_ns_values(df):

    vals = _numeric_column(df, "duration_time/operations")
    if vals is None:
        return pd.Series(dtype=float)
    try:
        threads = _numeric_column(df, "threads")
    except Exception:
        return vals
    if threads is None:
        return vals
    try:
        vals = vals.copy()
        if bool(threads.notna().any()):
            tmask = threads.notna() & (threads != 0)
            vals[tmask] = vals[tmask] / threads[tmask]
            vals[~tmask] = float("nan")
    except Exception:
        pass
    return vals


def _apply_duration_label(ax, event_group, duration_label):
    if not duration_label:
        return
    try:
        events = set(event_group or [])
    except Exception:
        return
    if not (
        {"duration_time", "duration_time/operations", "duration_time/threads"} & events
        or any(str(e).startswith("duration_time/") for e in events)
    ):
        return
    try:
        if str(ax.get_xlabel()).startswith(
            ("duration_time", "duration_time/operations")
        ):
            ax.set_xlabel(duration_label)
    except Exception:
        pass
    try:
        if str(ax.get_ylabel()).startswith(
            ("duration_time", "duration_time/operations")
        ):
            ax.set_ylabel(duration_label)
    except Exception:
        pass


def _bar_mean_dots(ax):
    try:
        patches = list(getattr(ax, "patches", []) or [])
    except Exception:
        return
    for patch in patches:
        try:
            w = patch.get_width()
            h = patch.get_height()
            if not w > 0 or not h > 0:
                continue
            x = patch.get_x() + w / 2.0
            y = h
        except Exception:
            continue
        try:
            ax.scatter(
                [x],
                [y],
                s=_BAR_DOT_SIZE,
                c="white",
                edgecolors="black",
                linewidths=0.8,
                zorder=5,
            )
        except Exception:
            pass


def _needs_ecdf_axis(type_group):
    names = {str(name).strip().lower() for name in type_group}
    return "ecdf" in names and bool(names & {"hist", "kde"})


def _ecdf_axis(ax):
    secondary = ax.twinx()
    try:
        secondary.grid(False)
    except Exception:
        pass
    for side in ("top", "left", "bottom"):
        try:
            secondary.spines[side].set_visible(False)
        except Exception:
            pass
    try:
        secondary.spines["right"].set_visible(True)
    except Exception:
        pass
    try:
        secondary.set_ylim(0, 1.02)
    except Exception:
        pass
    try:
        secondary.set_ylabel("ECDF")
    except Exception:
        pass
    return secondary


def _style_axes(ax):
    ax.grid(True, linestyle="--", linewidth=0.7, alpha=0.45)
    ax.set_axisbelow(True)
    for spine in ("top", "right"):
        if spine in ax.spines:
            ax.spines[spine].set_visible(False)
    try:
        sns.despine(ax=ax, top=True, right=True)
    except Exception:
        pass


def _legend_right(labels):
    if not labels:
        return 1.0
    try:
        maxlen = max(len(str(lab)) for lab in labels)
    except Exception:
        maxlen = 20
    need = 0.05 + maxlen * 0.0075 + 0.03
    need = min(max(need, 0.12), 0.45)
    return 1.0 - need


def _ascii_canvas(fig):
    try:
        return "mpl_ascii" in type(fig.canvas).__module__
    except Exception:
        return False


def _ascii_legend_frames():
    if getattr(figure, "_perf_legend_frames", False):
        return
    original = figure.parse_artist

    def parse_artist(artist, insert_order):
        shapes, texts = original(artist, insert_order)
        if isinstance(artist, Legend):
            try:
                if not artist.get_frame_on():
                    shapes = [
                        shape
                        for shape in shapes
                        if not (len(shape.points) >= 4 and len(shape.lines) >= 4)
                    ]
            except Exception:
                pass
        return shapes, texts

    figure.parse_artist = parse_artist
    figure._perf_legend_frames = True


def _ascii_legend_height(fig, labels):
    try:
        height_in = float(fig.get_size_inches()[1])
    except Exception:
        height_in = 4.8
    if height_in <= 0:
        height_in = 4.8
    return (len(labels) + 2) * (1.8 / 12.0) / height_in


def _layout_renderer(fig):
    try:
        renderer = fig.canvas.get_renderer()
    except Exception:
        renderer = None
    if renderer is not None:
        return renderer
    canvas = fig.canvas
    try:
        FigureCanvasAgg(fig)
        fig.canvas.draw()
        return fig.canvas.get_renderer()
    except Exception:
        return None
    finally:
        try:
            fig.set_canvas(canvas)
        except Exception:
            pass


def _layout_with_legend(fig, leg, right):
    try:
        fig.tight_layout(rect=[0, 0, right, 1])
    except Exception:
        pass
    try:
        renderer = _layout_renderer(fig)
        leg_bb = leg.get_window_extent(renderer)
        fig_bb = fig.get_window_extent(renderer)
        overflow = max(
            float(leg_bb.x1 - fig_bb.x1),
            float(fig_bb.y0 - leg_bb.y0),
            float(leg_bb.y1 - fig_bb.y1),
        )
        if _ascii_canvas(fig):
            try:
                height_in = float(fig.get_size_inches()[1])
                rows = len(leg.get_texts()) + 2
                ascii_height = rows * (1.8 / 12.0) / height_in
                overflow = max(overflow, (ascii_height - 1.0) * float(fig_bb.height))
            except Exception:
                pass
    except Exception:
        overflow = 0.0
    return right, overflow


def _legend_kwargs(ncol=1):
    return dict(
        title=None,
        fontsize="medium",
        ncol=ncol,
        frameon=False,
        borderaxespad=0.0,
        borderpad=0.4,
        handlelength=1.6,
        handletextpad=0.4,
    )


def _legend_below_ncol(fig, labels):
    n = len(labels)
    try:
        maxlen = max(len(str(lab)) for lab in labels)
    except Exception:
        maxlen = 20
    try:
        fig_w_px = float(fig.get_size_inches()[0] * fig.dpi)
    except Exception:
        fig_w_px = 640.0
    col_w = maxlen * 6.5 + 50
    if n <= 2:
        ncol = n
    elif maxlen > 45:
        ncol = 1 if n <= 4 else 2
    elif maxlen > 28:
        ncol = min(n, 3)
    else:
        ncol = min(n, 6)
    ncol = max(1, ncol)
    while ncol > 1:
        total = ncol * col_w + (ncol - 1) * 20
        if total <= fig_w_px * 0.96:
            break
        ncol -= 1
    return ncol


def _move_legend_below(fig, handles, labels):
    try:
        for old in list(fig.legends):
            try:
                old.remove()
            except Exception:
                pass
    except Exception:
        pass
    ncol = _legend_below_ncol(fig, labels)
    leg = None
    bbox = None
    try:
        fig_w_px = float(fig.get_size_inches()[0] * fig.dpi)
    except Exception:
        fig_w_px = 640.0
    while True:
        leg = fig.legend(
            handles,
            labels,
            loc="lower left",
            bbox_to_anchor=(0.0, 0.0),
            **_legend_kwargs(ncol=ncol),
        )
        try:
            renderer = _layout_renderer(fig)
            bbox = leg.get_window_extent(renderer)
        except Exception:
            bbox = None
        if bbox is None or ncol <= 1 or bbox.width <= fig_w_px * 0.96:
            break
        try:
            leg.remove()
        except Exception:
            pass
        ncol -= 1
    bottom = 0.12
    ascii_canvas = _ascii_canvas(fig)
    if ascii_canvas:
        bottom = max(bottom, _ascii_legend_height(fig, labels) + 0.02)
    elif bbox is not None:
        try:
            fig_h_px = float(fig.get_size_inches()[1] * fig.dpi)
        except Exception:
            fig_h_px = 480.0
        if fig_h_px > 0:
            bottom = max(bottom, float(bbox.height) / fig_h_px + 0.02)
    bottom = min(max(bottom, 0.0), 0.9)

    def _apply(value):
        try:
            fig.tight_layout(rect=[0, value, 1, 1])
        except Exception:
            pass
        try:
            fig.subplots_adjust(bottom=value)
        except Exception:
            pass
        _layout_renderer(fig)

    _apply(bottom)
    try:
        renderer = _layout_renderer(fig)
        leg_bb = leg.get_window_extent(renderer)
        fig_h_px = float(fig.get_size_inches()[1] * fig.dpi)
        legend_top = float(leg_bb.y1)
        if ascii_canvas:
            legend_top = max(legend_top, _ascii_legend_height(fig, labels) * fig_h_px)
        need = bottom
        for ax in fig.axes:
            if not ax.get_visible():
                continue
            tight = ax.get_tightbbox(renderer)
            if tight is None:
                continue
            if legend_top > tight.y0 and leg_bb.x1 > tight.x0 and leg_bb.x0 < tight.x1:
                need = max(need, bottom + (legend_top - tight.y0) / fig_h_px + 0.01)
        need = min(need, 0.9)
        if need > bottom:
            bottom = need
            _apply(bottom)
    except Exception:
        pass
    return leg


def _legend_entries(axes):
    seen = {}
    for ax in axes:
        if not ax.get_visible():
            continue
        try:
            h, lab = ax.get_legend_handles_labels()
        except Exception:
            h, lab = [], []
        if h and lab:
            for hh, ll in zip(h, lab):
                if ll not in seen:
                    seen[ll] = hh
        try:
            leg = ax.get_legend()
        except Exception:
            leg = None
        if leg is not None:
            try:
                texts = [t.get_text() for t in leg.get_texts()]
            except Exception:
                texts = []
            try:
                lh = list(
                    getattr(leg, "legend_handles", getattr(leg, "legendHandles", []))
                    or []
                )
            except Exception:
                lh = []
            if texts and lh and len(texts) == len(lh):
                for hh, ll in zip(lh, texts):
                    if ll not in seen:
                        seen[ll] = hh
    return seen


def _single_legend(fig, axes, hue_order=None, prefer_below=False, entries=None):
    seen = dict(entries) if entries is not None else _legend_entries(axes)
    for ax in axes:
        try:
            leg = ax.get_legend()
        except Exception:
            leg = None
        if leg is not None:
            leg.remove()
    if not seen:
        return 0
    if hue_order:
        ordered = [(lab, seen[lab]) for lab in hue_order if lab in seen]
        ordered += [(lab, h) for lab, h in seen.items() if lab not in (hue_order or [])]
    else:
        ordered = list(seen.items())
    if not ordered:
        return 0
    labels, handles = zip(*ordered)
    if prefer_below:
        _move_legend_below(fig, handles, labels)
        return len(labels)
    right = _legend_right(labels)
    leg = fig.legend(
        handles,
        labels,
        title=None,
        loc="upper left",
        bbox_to_anchor=(right, 1.0),
        fontsize="medium",
        ncol=1,
        frameon=False,
        borderaxespad=0.0,
        borderpad=0.4,
        handlelength=1.6,
        handletextpad=0.4,
    )
    _, overflow = _layout_with_legend(fig, leg, right)
    if overflow > 1:
        _move_legend_below(fig, handles, labels)
    return len(labels)


def _resolve_plot_paths(output, type_groups):

    names = ["+".join(g) for g in type_groups]
    base = Path(str(output))
    if base.suffix.lower() in _IMAGE_EXTS:
        if len(names) == 1:
            return [base]
        return [base.with_name(f"{base.stem}_{n}{base.suffix}") for n in names]
    return [base / f"{n}.png" for n in names]


def _save_ascii_fig(fig, path):
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        _ascii_prepare(fig)
        FigureCanvasAscii(fig).print_txt(str(path))
    except Exception:
        printer = getattr(getattr(fig, "canvas", None), "print_txt", None)
        if printer is None:
            raise
        printer(str(path))
    finally:
        try:
            plt.close(fig)
        except Exception:
            pass
    return str(path)


def _save_fig(fig, path):
    suffix = path.suffix.lower()
    if suffix not in _IMAGE_EXTS:
        ascii_canvas = _ascii_canvas(fig)
        try:
            ascii_canvas = ascii_canvas or _is_ascii_backend(plt.get_backend())
        except Exception:
            pass
        if ascii_canvas:
            return _save_ascii_fig(fig, path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path)
    try:
        plt.close(fig)
    except Exception:
        pass
    return str(path)


def _is_ascii_backend(backend):
    return "ascii" in str(backend or "").lower()


def _is_agg_backend(backend):
    text = str(backend or "").strip().lower()
    return text in ("agg", "module://matplotlib.backends.backend_agg") or text.endswith(
        ".backend_agg"
    )


def _log10(values, floor):
    try:
        arr = np.asarray(values, dtype=float)
    except Exception:
        return values
    try:
        with np.errstate(divide="ignore", invalid="ignore"):
            positive = np.isfinite(arr) & (arr > 0)
            out = np.full(arr.shape, np.nan)
            out[positive] = np.log10(arr[positive])
            if floor is not None and floor > 0:
                out[~positive] = math.log10(floor)
        return out
    except Exception:
        return values


def _log_xy(values, xlog, ylog, xfloor, yfloor):
    try:
        arr = np.array(values, dtype=float, copy=True)
    except Exception:
        return values
    if arr.size == 0 or arr.ndim < 2:
        return arr
    if xlog:
        arr[..., 0] = _log10(arr[..., 0], xfloor)
    if ylog:
        arr[..., 1] = _log10(arr[..., 1], yfloor)
    return arr


def _ascii_log_axes(ax, update_axis=True):
    try:
        xlog = ax.get_xscale() == "log"
        ylog = ax.get_yscale() == "log"
    except Exception:
        return
    if not (xlog or ylog):
        return
    try:
        xlim = sorted(float(value) for value in ax.get_xlim())
        ylim = sorted(float(value) for value in ax.get_ylim())
    except Exception:
        return
    xfloor, _xceil = xlim
    yfloor, _yceil = ylim
    try:
        xticks = [float(value) for value in ax.get_xticks()]
    except Exception:
        xticks = []
    try:
        yticks = [float(value) for value in ax.get_yticks()]
    except Exception:
        yticks = []
    for line in list(ax.lines):
        with contextlib.suppress(Exception):
            line.set_data(
                _log10(line.get_xdata(), xfloor) if xlog else line.get_xdata(),
                _log10(line.get_ydata(), yfloor) if ylog else line.get_ydata(),
            )
    for coll in list(ax.collections):
        with contextlib.suppress(Exception):
            offsets = coll.get_offsets()
            if offsets is not None and len(offsets):
                coll.set_offsets(_log_xy(offsets, xlog, ylog, xfloor, yfloor))
        with contextlib.suppress(Exception):
            coll.set_segments(
                [
                    _log_xy(seg, xlog, ylog, xfloor, yfloor)
                    for seg in coll.get_segments()
                ]
            )
        with contextlib.suppress(Exception):
            coll.set_verts(
                [
                    _log_xy(path.vertices, xlog, ylog, xfloor, yfloor)
                    for path in coll.get_paths()
                ]
            )
    for patch in list(ax.patches):
        with contextlib.suppress(Exception):
            if isinstance(patch, Rectangle):
                x, y = float(patch.get_x()), float(patch.get_y())
                width, height = float(patch.get_width()), float(patch.get_height())
                if xlog and x + width > 0:
                    lo = xfloor if x <= 0 else x
                    if lo > 0:
                        patch.set_x(math.log10(lo))
                        patch.set_width(
                            max(0.0, math.log10(x + width) - math.log10(lo))
                        )
                if ylog and y + height > 0:
                    lo = yfloor if y <= 0 else y
                    if lo > 0:
                        patch.set_y(math.log10(lo))
                        patch.set_height(
                            max(0.0, math.log10(y + height) - math.log10(lo))
                        )
                continue
            if hasattr(patch, "get_xy") and hasattr(patch, "set_xy"):
                patch.set_xy(_log_xy(patch.get_xy(), xlog, ylog, xfloor, yfloor))
            else:
                path = patch.get_path()
                patch.set_path(
                    _MplPath(
                        _log_xy(path.vertices, xlog, ylog, xfloor, yfloor),
                        path.codes,
                    )
                )
    if not update_axis:
        return
    for axis, is_log, (lo, hi), saved in (
        ("x", xlog, xlim, xticks),
        ("y", ylog, ylim, yticks),
    ):
        if not is_log:
            continue
        with contextlib.suppress(Exception):
            getattr(ax, f"set_{axis}scale")("linear")
            if lo > 0:
                getattr(ax, f"set_{axis}lim")(math.log10(lo), math.log10(hi))
            ticks = [value for value in saved if lo <= value <= hi and value > 0]
            if ticks:
                getattr(ax, f"set_{axis}ticks")([math.log10(value) for value in ticks])
                getattr(ax, f"set_{axis}ticklabels")([f"{value:g}" for value in ticks])


def _ascii_canvas_guard():
    if getattr(AsciiCanvas, "_perf_bounds_guard", False):
        return

    def add(self, point, glyph):
        try:
            row, column = point.get_row_column_coords(self.height, self.width)
        except Exception:
            return self
        if 0 <= row < self.height and 0 <= column < self.width:
            self.array[row][column] = glyph
        return self

    AsciiCanvas.add = add
    AsciiCanvas._perf_bounds_guard = True


def _ascii_prepare(fig):
    _ascii_canvas_guard()

    for ax in fig.axes:
        try:
            leg = ax.get_legend()
        except Exception:
            leg = None
        if leg is not None:
            try:
                leg.remove()
            except Exception:
                pass
        try:
            xlo, _ = ax.get_xlim()
            ylo, _ = ax.get_ylim()
        except Exception:
            xlo = ylo = 0.0
        for line in list(ax.lines):
            try:
                x = np.asarray(line.get_xdata(), dtype=float)
                y = np.asarray(line.get_ydata(), dtype=float)
            except Exception:
                continue
            if np.isnan(x).any() or np.isnan(y).any():
                try:
                    line.remove()
                except Exception:
                    pass
                continue
            if not np.isfinite(x).all() or not np.isfinite(y).all():
                x = np.where(np.isfinite(x), x, xlo)
                y = np.where(np.isfinite(y), y, ylo)
                try:
                    line.set_data(x, y)
                except Exception:
                    pass
        for coll in list(ax.collections):
            if isinstance(coll, LineCollection):
                segments = []
                try:
                    raw = coll.get_segments()
                except Exception:
                    raw = []
                for seg in raw:
                    arr = np.asarray(seg, dtype=float)
                    if len(arr) < 2 or not np.isfinite(arr).all():
                        continue
                    if len(arr) == 2:
                        segments.append(arr)
                    else:
                        segments.extend(arr[i : i + 2] for i in range(len(arr) - 1))
                try:
                    if segments:
                        coll.set_segments(segments)
                    else:
                        coll.remove()
                except Exception:
                    pass
            elif hasattr(coll, "get_offsets"):
                try:
                    offsets = np.asarray(coll.get_offsets(), dtype=float)
                    good = np.isfinite(offsets).all(axis=1)
                    if good.any():
                        coll.set_offsets(offsets[good])
                        try:
                            if np.asarray(coll.get_facecolor()).size == 0:
                                edge = np.asarray(coll.get_edgecolor())
                                if edge.size:
                                    coll.set_facecolor(edge[:1])
                                else:
                                    coll.remove()
                        except Exception:
                            pass
                    else:
                        coll.remove()
                except Exception:
                    pass
        for patch in list(ax.patches):
            try:
                values = (
                    patch.get_x(),
                    patch.get_y(),
                    patch.get_width(),
                    patch.get_height(),
                )
            except Exception:
                continue
            if (
                not all(np.isfinite(v) for v in values)
                or not values[2]
                or not values[3]
            ):
                try:
                    patch.remove()
                except Exception:
                    pass
    for leg in list(fig.legends):
        try:
            leg.remove()
        except Exception:
            pass


def _show_or_save(fig, output_path):
    if output_path is None:
        plt.show()
        return None
    return _save_fig(fig, output_path)


def _is_window_backend(backend):
    text = str(backend or "").strip().lower()
    if not text or _is_agg_backend(text) or "inline" in text:
        return False
    return any(name in text for name in ("qt", "gtk", "tk", "wx", "macosx", "cocoa"))


def _window_backend_available(name):
    modules = _WINDOW_BACKEND_MODULES.get(name)
    if not modules:
        return True
    for module in modules:
        try:
            if find_spec(module) is not None:
                return True
        except Exception:
            continue
    return False


def _window_backend(mpl):
    try:
        current = mpl.get_backend()
    except Exception:
        current = ""
    if _is_window_backend(current):
        return current
    candidates = []
    for name in ("qtagg", "tkagg", "gtk4agg", "gtk3agg", "wxagg", "macosx"):
        if name not in candidates:
            candidates.append(name)
    try:
        candidates.extend(rcsetup.interactive_bk)
    except Exception:
        pass
    for name in candidates:
        if not _is_window_backend(name) or not _window_backend_available(name):
            continue
        try:
            mpl.use(name, force=True)
            selected = mpl.get_backend()
        except Exception:
            continue
        if _is_window_backend(selected):
            return selected
    try:
        default = mpl.rcParamsDefault.get("backend")
    except Exception:
        default = None
    if _is_window_backend(default):
        return default
    return current or "agg"


def _backend_name(mpl, backend):
    text = str(backend).strip()
    if text.lower() in ("window", "gui"):
        return _window_backend(mpl)
    if text.lower() == "sixel":
        return _sixel_backend_name() or _BACKEND_ALIASES["sixel"]
    return _BACKEND_ALIASES.get(text.lower(), text)


def _stdout_isatty():
    try:
        return bool(sys.stdout.isatty())
    except Exception:
        return False


def _module_available(name):
    try:
        import_module(name)
        return True
    except Exception:
        return False


def _sixel_backend_name():
    for module in _SIXEL_MODULES:
        if _module_available(module):
            return f"module://{module}"
    return None


def _da1_supports_sixel(data):
    for match in _DA1_RE.finditer(bytes(data or b"")):
        params = match.group(1).split(b";")
        if b"4" in params:
            return True
    return False


def _query_sixel_support(timeout=0.2):
    try:
        fd = os.open("/dev/tty", os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
    except Exception:
        return False
    attrs = None
    try:
        attrs = termios.tcgetattr(fd)
        raw = list(attrs)
        raw[3] &= ~(termios.ICANON | termios.ECHO)
        raw[6][termios.VMIN] = 0
        raw[6][termios.VTIME] = 1
        termios.tcsetattr(fd, termios.TCSANOW, raw)
        os.write(fd, b"\x1b[c")
        deadline = time.monotonic() + max(0.01, float(timeout))
        data = b""
        while time.monotonic() < deadline:
            wait = max(0.0, deadline - time.monotonic())
            ready, _, _ = select.select([fd], [], [], wait)
            if not ready:
                break
            try:
                chunk = os.read(fd, 1024)
            except BlockingIOError:
                continue
            if not chunk:
                break
            data += chunk
            if _DA1_RE.search(data):
                break
        return _da1_supports_sixel(data)
    except Exception:
        return False
    finally:
        if attrs is not None:
            try:
                termios.tcsetattr(fd, termios.TCSANOW, attrs)
            except Exception:
                pass
        try:
            os.close(fd)
        except Exception:
            pass


def _terminal_identity():
    return (
        str(os.environ.get("TERM", "") or "").strip().lower(),
        str(os.environ.get("TERM_PROGRAM", "") or "").strip().lower(),
        str(os.environ.get("LC_TERMINAL", "") or "").strip().lower(),
        _stdout_isatty(),
    )


@functools.cache
def _terminal_capabilities(term, _program, _lc_terminal, tty):
    usable = bool(tty) or term not in ("", "dumb", "unknown")
    sixel = bool(usable and tty and _query_sixel_support())
    return {"sixel": sixel, "ascii": usable}


def _terminal_supports_sixel():
    return bool(_terminal_capabilities(*_terminal_identity()).get("sixel"))


def _terminal_supports_ascii():
    return bool(_terminal_capabilities(*_terminal_identity()).get("ascii"))


def _auto_backend(mpl, current=None):
    if os.environ.get("MPLBACKEND"):
        return mpl.get_backend()
    try:
        current = mpl.get_backend() if current is None else current
    except Exception:
        current = ""
    if "inline" in str(current or "").lower():
        return current
    candidates = []
    if _terminal_supports_sixel() and shutil.which("convert"):
        sixel_backend = _sixel_backend_name()
        if sixel_backend:
            candidates.append(sixel_backend)
    if _terminal_supports_ascii() and _module_available("mpl_ascii"):
        candidates.append("module://mpl_ascii")
    candidates.append("Agg")
    for name in candidates:
        try:
            mpl.use(name, force=True)
            return mpl.get_backend()
        except Exception:
            continue
    try:
        return mpl.get_backend()
    except Exception:
        return None


def _ensure_backend(backend=None):
    text = "" if backend is None else str(backend).strip()
    if text.lower() not in _BACKEND_AUTO:
        try:
            mpl.use(_backend_name(mpl, text), force=True)
        except Exception as ex:
            raise ValueError(f"cannot use matplotlib backend {backend!r}: {ex}") from ex
        return mpl.get_backend()
    return _auto_backend(mpl)


sns = _LazyModule("seaborn")
plt = _LazyModule("matplotlib.pyplot")
