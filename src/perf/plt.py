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

import builtins
import contextlib
import copy
import functools
import inspect
import math
import os
import re
import select
import shutil
import sys
import termios
import threading
import time
import warnings
from fnmatch import fnmatchcase
from importlib import import_module
from importlib.util import find_spec
from pathlib import Path

import matplotlib as mpl
import numpy as np
import pandas as pd
from matplotlib import rcsetup
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.collections import LineCollection
from matplotlib.legend import Legend
from matplotlib.lines import Line2D
from matplotlib.patches import Polygon, Rectangle
from matplotlib.path import Path as _MplPath
from mpl_ascii.parsing import figure
from mpl_ascii.rendering.canvas import AsciiCanvas
from mpl_ascii.rendering.canvas_manager import FigureCanvasAscii

from . import cfg as _cfg, data as _data
from .arch import arch as get_arch
from .core.pmc import _LazyModule, _split_groups, _text, serialized

__all__ = [
    "PlotConfig",
    "ensure_group",
    "flow_graph",
    "plot",
]

_CHART = {
    "ecdf": lambda df, e, **k: _ecdf(df, e, **k),
    "point": lambda df, e, **k: _cat(df, e, _sns.pointplot, **k),
    "scatter": lambda df, e, **k: _scatter(df, e, **k),
    "line": lambda df, e, **k: _line(df, e, **k),
    "hist": lambda df, e, **k: _dist(df, e, _sns.histplot, element="step", **k),
    "bar": lambda df, e, **k: _cat(df, e, _sns.barplot, **k),
    "box": lambda df, e, **k: _cat(df, e, _sns.boxplot, **k),
    "boxen": lambda df, e, **k: _cat(df, e, _sns.boxenplot, **k),
    "rug": lambda df, e, **k: _dist(df, e, _sns.rugplot, **k),
    "kde": lambda df, e, **k: _dist(df, e, _sns.kdeplot, **k),
    "violin": lambda df, e, **k: _cat(df, e, _sns.violinplot, **k),
    "strip": lambda df, e, **k: _cat(df, e, _sns.stripplot, **k),
    "swarm": lambda df, e, **k: _cat(df, e, _sns.swarmplot, **k),
    "cfg": lambda df, e, **k: _draw_flow(_plt.gca(), _flow_for(df)),
}
_ERRORBAR_CHARTS = {"line", "bar", "point"}
_CATEGORICAL_CHARTS = {
    "bar",
    "point",
    "box",
    "boxen",
    "violin",
    "strip",
    "swarm",
}
_ERRORBAR_CAPS = 0.1
_LINE_ERR_CAPS = 3
_BAR_DOT_SIZE = 20
_TERMINAL_CELL_W = 7.0
_TERMINAL_CELL_H = 14.0
_SCREEN_MARGIN = 0.92
_ASCII_LEGEND_MAX = 8
_LEGEND_SUPPRESS_GROUPS = 24
_CHART_CELL_IN = (5.0, 4.0)
_MAX_FIGURE_IN = (16.0, 12.0)
_NOTEBOOK_MAX_WIDTH_IN = 10.0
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
_SIXEL_MODULES = ("matplotlib-backend-sixel", "matplotlib_backend_sixel")
_NOTEBOOK_BACKEND_TOKENS = ("inline", "nbagg", "widget", "ipympl")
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
_DEFAULT_ARCH = get_arch()
_ASM_COLUMNS = (
    _DEFAULT_ARCH._ASM_INTEL_COLUMN,
    _DEFAULT_ARCH._ASM_ATT_COLUMN,
    *_DEFAULT_ARCH._ASM_HEADER_COLUMNS,
)
_ASM_COLUMNS_LABEL = (
    f"{_DEFAULT_ARCH._ASM_INTEL_COLUMN}/{_DEFAULT_ARCH._ASM_ATT_COLUMN}"
)
_sns = _LazyModule("seaborn")
_plt = _LazyModule("matplotlib.pyplot")


class PlotConfig:
    def __init__(self):
        self._params = _plot_cfg(None)
        self._raw = None
        self.__name__ = "plot"
        self.__qualname__ = "plot"
        self.__module__ = __name__
        target = globals().get("plot")
        if target is not None:
            self.__doc__ = target.__doc__
            self.__wrapped__ = target
            self.__signature__ = inspect.signature(target)

    def __call__(self, *args, **kwargs):
        if "config" not in kwargs and len(args) <= 6:
            with _PLOT_LOCK:
                saved = self._raw
            if saved is not None:
                kwargs["config"] = copy.deepcopy(saved)
        return plot(*args, **kwargs)

    def __getattr__(self, name):
        if name in ("_params", "_raw"):
            raise AttributeError(name)
        module = sys.modules.get("perf.plot")
        if module is None:
            raise AttributeError(name)
        return getattr(module, name)

    @property
    def config(self):
        with _PLOT_LOCK:
            return dict(self._params)

    @config.setter
    def config(self, value):
        with _PLOT_LOCK:
            self._params = _plot_cfg(value)
            if value is None:
                self._raw = None
            else:
                try:
                    raw = value if isinstance(value, dict) else vars(value)
                    self._raw = copy.deepcopy(raw)
                except Exception:
                    self._raw = None


def flow_graph(source):
    if isinstance(source, dict) and "nodes" in source:
        return source
    if isinstance(source, pd.DataFrame):
        return _flow_from_frame(source)
    raise ValueError(
        f"cfg requires a DataFrame with address, size, and {_ASM_COLUMNS_LABEL} columns"
    )


def ensure_group(df, groupby=None):
    df = df.copy()
    df, keys = _resolve_group_keys(df, groupby)
    if not keys:
        return df, None
    if len(keys) == 1:
        col = keys[0]
        try:
            df[col] = _data._group_series(df[col])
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
            cleaned = [_data._group_series(df[k]) for k in keys]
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
                parts = [_data._group_series(df[k]).to_numpy(dtype=str) for k in keys]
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
    if not isinstance(df, pd.DataFrame):
        raise ValueError("plot expects a pandas DataFrame")
    if filter:
        df = _data.query(df, filter)
    if event is None:
        event = _cfg.perfconfig_list("plot", "event") or ["auto/operations"]
    event = _data.expand_aliases(event)
    xaxis = _data.expand_aliases(xaxis)
    yaxis = _data.expand_aliases(yaxis)
    if type is None:
        type = _cfg.perfconfig_scalar("plot", "type")
    requested_backend = _cfg.plot_backend(config)
    auto_backend = requested_backend is None or str(
        requested_backend
    ).strip().lower() in (_BACKEND_AUTO)
    if auto_backend and output is not None:
        backend = _ensure_backend("Agg")
    else:
        backend = _ensure_backend(requested_backend)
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
        saved = _plot_flow_groups(df, cfg_overlays, flow_output, ascii_backend)
        type_rows = [
            [col for col in row if "cfg" not in col]
            for row in type_rows
            if [col for col in row if "cfg" not in col]
        ]
        type_rows = [row for row in type_rows if row]
        if not type_rows:
            return saved
    raw_groups = _split_groups(event, ["duration_time"])
    requested = []
    for group in raw_groups:
        for name in group:
            if name not in requested:
                requested.append(name)
    try:
        requested = _data.expand_auto(df, requested)
        requested = _data.expand_names(
            df,
            requested,
            pool=_data.metric_columns(df) + _data.data_columns(df),
        )
    except Exception:
        pass
    requested = list(dict.fromkeys(str(name) for name in requested))
    if not requested:
        raise KeyError(
            "event(s) not found in data: no metric columns found; "
            "pass an explicit event"
        )
    missing_exprs = [
        name
        for name in requested
        if name not in df.columns and _data._expression_like(name)
    ]
    if missing_exprs:
        try:
            df, _evaluated = _data.eval_events(df, missing_exprs)
        except (Exception, SystemExit):
            pass
    missing = [e for e in requested if e not in df.columns]
    if missing:
        raise KeyError(f"event(s) not found in data: {', '.join(missing)}")
    df = _coerce_bool_event_columns(df, requested)
    event_groups = [[name] for name in requested]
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
    if output is None:
        available = (
            (_NOTEBOOK_MAX_WIDTH_IN, _MAX_FIGURE_IN[1])
            if _is_notebook_backend()
            else _available_inches(None)
        )
    else:
        available = None
    nrows = len(type_rows)
    ncols = max((len(row) * len(event_groups) for row in type_rows), default=0)
    if nrows == 0 or ncols == 0:
        return saved
    rows, cols, cell_w, cell_h = _grid_for_explicit(nrows, ncols, metric_path)
    fig, axes = _plt.subplots(rows, cols, squeeze=False)
    fig.set_size_inches(cols * cell_w, rows * cell_h)
    flat = [ax for row in axes for ax in row]
    secondaries = []
    suppress_legend = bool(
        label is not None
        and hue_order is not None
        and len(hue_order) > _LEGEND_SUPPRESS_GROUPS
    )
    extras = {}
    y_cache = {}
    panels = []
    for row_idx, type_row in enumerate(type_rows):
        col_idx = 0
        for type_overlay in type_row:
            for event_overlay in event_groups:
                panels.append((row_idx, col_idx, type_overlay, event_overlay))
                col_idx += 1
    wrapped = (rows, cols) != (nrows, ncols)
    assignments = []
    used = set()
    for panel_idx, (row_idx, col_idx, type_overlay, event_overlay) in enumerate(panels):
        ax = flat[panel_idx] if wrapped else axes[row_idx][col_idx]
        assignments.append((ax, type_overlay, event_overlay))
        used.add(id(ax))
    for ax in flat:
        if id(ax) not in used:
            ax.set_visible(False)
    for ax, type_overlay, event_overlay in assignments:
        _plt.sca(ax)
        overlay_names = {str(name).strip().lower() for name in type_overlay}
        xlog = logx and not (overlay_names and overlay_names <= _CATEGORICAL_CHARTS)
        ylog = logy and overlay_names != {"rug"}
        ax._perf_logx = xlog
        secondary = _ecdf_axis(ax) if _needs_ecdf_axis(type_overlay) else None
        if secondary is not None:
            secondary._perf_logx = xlog
            secondaries.append(secondary)
        ys = [
            y_cache.setdefault((yaxis, ev), _yaxis(df, yaxis, ev))
            for ev in event_overlay
        ]
        for y, ev in zip(ys, event_overlay):
            extra = extras.get(ev)
            if extra is None:
                extra = _extra_for_event(df, label, hue_order, palette, ev)
                extras[ev] = extra
            for name in type_overlay:
                use_secondary = secondary is not None and name == "ecdf"
                target = secondary if use_secondary else ax
                call_kw = dict(extra)
                call_kw["ax"] = target
                if suppress_legend:
                    call_kw["legend"] = False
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
        if xlog:
            ax.set_xscale("log")
        if ylog:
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
    if suppress_legend:
        entries = _proxy_legend_entries(extras, hue_order, palette)
    else:
        entries = _legend_entries(flat + secondaries) if ascii_backend else None
    if ascii_backend:
        _ascii_legend_frames()
        _ascii_prepare(fig)
    nleg = _single_legend(
        fig,
        flat + secondaries,
        hue_order,
        entries=entries,
        max_size=available,
    )
    if not nleg:
        _tight_layout(fig)
    res = _show_or_save(fig, metric_path)
    if res is not None:
        saved.append(res)
    return saved


def _coerce_bool_event_columns(df, events):
    out = df
    for event in events:
        if event not in out.columns:
            continue
        series = out[event]
        try:
            if pd.api.types.is_bool_dtype(series):
                values = [
                    float("nan") if pd.isna(value) else float(bool(value))
                    for value in series.tolist()
                ]
            else:
                raw = [value for value in series.tolist() if not pd.isna(value)]
                if not raw:
                    continue
                texts = {str(value).strip().lower() for value in raw}
                if not texts <= {"true", "false"}:
                    continue
                values = []
                for value in series.tolist():
                    if pd.isna(value):
                        values.append(float("nan"))
                        continue
                    values.append(1.0 if str(value).strip().lower() == "true" else 0.0)
            if out is df:
                out = df.copy()
            out[event] = values
        except Exception:
            continue
    return out


def _tight_layout(fig):
    try:
        with warnings.catch_warnings():
            warnings.filterwarnings("ignore", message=r"Tight layout not applied.*")
            fig.tight_layout()
    except Exception:
        pass


def _chart_help():
    metric = ", ".join(sorted(name for name in _CHART if name != "cfg"))
    return "\n".join(
        (
            "available plot types:",
            "  auto: picks cfg for analyze rows with address, size, and "
            "assembly columns, line with -x, ecdf otherwise",
            f"  cfg: requires address, size, and {_ASM_COLUMNS_LABEL} columns",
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
                pass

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
    if output_path is None and _is_notebook_backend():
        cw, ch = cell
        if nrows == 1 and ncols == 1:
            if cw > _NOTEBOOK_MAX_WIDTH_IN:
                scale = _NOTEBOOK_MAX_WIDTH_IN / cw
                cw *= scale
                ch *= scale
            return 1, 1, cw, ch
        total = nrows * ncols
        max_cols = (
            max(1, int(_NOTEBOOK_MAX_WIDTH_IN // cw)) if cw > 0 else max(nrows, ncols)
        )
        cols = max(1, min(total, max_cols))
        rows = -(-total // cols)
        return rows, cols, cw, ch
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


def _empty_flow(name=""):
    return {"nodes": [], "edges": [], "entry": None, "name": name}


def _plain_asm_text(asm):
    return str(asm or "").strip()


def _asm_parts(asm):
    text = _plain_asm_text(asm)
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
        address, size, assembly = _flow_columns(df)
        return address is not None and size is not None and assembly is not None
    except Exception:
        return False


def _missing_flow_columns(df):
    try:
        address, size, assembly = _flow_columns(df)
    except Exception:
        return ["address", "size", _ASM_COLUMNS_LABEL]
    return [
        name
        for name, column in (
            ("address", address),
            ("size", size),
            (_ASM_COLUMNS_LABEL, assembly),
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
    return any(column in columns for column in ("address", "encoding", "size"))


def _flow_from_frame(df):
    if not isinstance(df, pd.DataFrame) or df.empty:
        return _empty_flow()
    if not _has_flow_columns(df):
        return _empty_flow()
    addr_col, size_col, asm_col = _flow_columns(df)
    if addr_col is None:
        return _empty_flow()
    records = {}
    try:
        addr_vals = df[addr_col].tolist()
        size_vals = df[size_col].tolist()
        asm_vals = df[asm_col].tolist()
    except Exception:
        return _empty_flow()
    for position, (size_raw, asm_raw) in enumerate(zip(size_vals, asm_vals)):
        try:
            size = int(size_raw)
        except (TypeError, ValueError):
            continue
        try:
            addr_raw = addr_vals[position]
            addr = int(addr_raw, 0) if isinstance(addr_raw, str) else int(addr_raw)
        except (IndexError, TypeError, ValueError):
            continue
        if addr in records:
            continue
        records[addr] = {
            "address": addr,
            "size": max(0, size),
            "asm": _plain_asm_text(asm_raw),
        }
    items = list(records.values())
    if not items:
        return _empty_flow()
    for record in items:
        mnemonic, operand = _asm_parts(record["asm"])
        record["mnemonic"] = mnemonic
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
        mnemonic = record["mnemonic"]
        target = record.get("target")
        if target in addresses:
            record["target"] = target
            leaders.add(target)
        record["branch"] = _is_branch(mnemonic)
        record["terminator"] = _is_terminator(mnemonic)
        if record["branch"] or record["terminator"]:
            if i + 1 < len(items):
                leaders.add(items[i + 1]["address"])

    blocks = []
    current = []
    for record in items:
        if current:
            previous = current[-1]
            if (
                record["address"] in leaders
                or previous["branch"]
                or previous["terminator"]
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
        mnemonics = [record["mnemonic"] for record in block]
        nodes.append(
            {
                "id": start,
                "address": start,
                "size": sum(max(1, record["size"]) for record in block),
                "kind": _node_kind(
                    start,
                    mnemonics[-1],
                    any(record["branch"] for record in block),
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
        mnemonic = last["mnemonic"]
        target = last.get("target")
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


def _flow_for(df):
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
    sixel = _is_sixel_backend(_plt.get_backend())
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


def _flow_dot_source(graph):
    graph = graph or _empty_flow()
    nodes = list(graph.get("nodes") or [])
    edges = list(graph.get("edges") or [])
    lines = [
        "digraph cfg {",
        '    graph [rankdir="TB", splines="ortho", nodesep="0.14", '
        'ranksep="0.24", bgcolor="white", pad="0.05"];',
        '    node [shape="box", style="filled", fontname="monospace", '
        'fontsize=8, margin="0.03,0.015", penwidth="0.7"];',
        '    edge [fontname="monospace", fontsize=7, arrowsize="0.45"];',
    ]
    if not nodes:
        lines.append(
            '    "empty" [label="no control flow data", shape="plaintext", '
            'style="", fontcolor="#6b7280"];'
        )
        lines.append("}")
        return "\n".join(lines)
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
        lines.append(
            f'    "{ids[node_id]}" [label="{_dot_label([header, *body])}", '
            f'fillcolor="{style["face"]}", color="{style["edge"]}", '
            'fontcolor="#111827"];'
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
        attributes = [
            f'color="{style["color"]}"',
            f'style="{style_name}"',
            f'penwidth="{style["width"]}"',
        ]
        if label is not None:
            attributes.append(f'label="{label}"')
        lines.append(
            f'    "{ids[source]}" -> "{ids[target]}" [{", ".join(attributes)}];'
        )
    lines.append("}")
    return "\n".join(lines)


def _flow_render_dot(graph, output_path):
    path = Path(str(output_path))
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.suffix.lower() in (".dot", ".gv"):
        path.write_text(f"{_flow_dot_source(graph)}\n", encoding="utf-8")
        return str(path)
    fig, ax = _plt.subplots()
    try:
        _draw_flow(ax, graph)
        if path.suffix.lower() in _IMAGE_EXTS:
            fig.savefig(path)
        else:
            fig.savefig(path, format="png")
    finally:
        try:
            _plt.close(fig)
        except Exception:
            pass
    return str(path)


def _show_flow(graph):
    fig, ax = _plt.subplots()
    try:
        if _is_window_backend(_plt.get_backend()):
            fig.canvas.manager.show()
    except Exception:
        pass
    _draw_flow(ax, graph)
    try:
        fig.canvas.draw_idle()
    except Exception:
        pass
    _show_or_save(fig, None)


def _plot_flow_groups(df, type_groups, output, ascii_backend):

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
    graph = _flow_for(df)
    try:
        nodes = list((graph or {}).get("nodes") or [])
    except Exception:
        nodes = []
    if not nodes and isinstance(df, pd.DataFrame) and not df.empty:
        if not _has_flow_columns(df):
            raise ValueError(
                "no control flow data: cfg needs address, size, and "
                f"{_ASM_COLUMNS_LABEL} columns (use `perf analyze -e "
                f"address,size,{_DEFAULT_ARCH._ASM_INTEL_COLUMN}`)\n"
                f"{_chart_help()}"
            )
    saved = []
    for output_path in paths:
        if output_path is None:
            _show_flow(graph)
            continue
        suffix = Path(str(output_path)).suffix.lower()
        if suffix in (".dot", ".gv"):
            saved.append(_flow_render_dot(graph, output_path))
            continue
        if ascii_backend and suffix not in _IMAGE_EXTS:
            fig, ax = _plt.subplots()
            _draw_flow(ax, graph)
            saved.append(_save_ascii_fig(fig, Path(str(output_path))))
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
                pass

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
                grouped = df.groupby(keys, dropna=False)
                ngroups = max(1, int(grouped.ngroups))
            except Exception:
                grouped = None
                ngroups = 1
            if ngroups > cap:
                return df.sample(n=cap, random_state=0).reset_index(drop=True)
            quota = max(1, cap // ngroups)
            if grouped is None:
                grouped = df.groupby(keys, dropna=False)
            parts = []
            for _, part in grouped:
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
    if math.isnan(sd):
        sd = 0.0
    low = max(0.0, mean - sd)
    return (low, max(low, mean + sd))


def _apply_plot_config(config=None):
    flat, style = _split_config(config)
    params = dict(flat)
    if style:
        _plt.style.use(style)
    _set_rcparams(params)
    if style is not None:
        params["style"] = style
    return params


def _plot_cfg(config=None):
    return _apply_plot_config(config)


def _plot_options(config=None):
    _apply_plot_config(config)
    return _cfg.plot_flag(config, "logx"), _cfg.plot_flag(config, "logy")


def _split_config(config):
    flat = dict(_cfg.plot_config(config))
    style = flat.pop("style", None)
    flat.pop("backend", None)
    for key in _BEHAVIOR:
        flat.pop(key, None)
    for key in ("type", "group-by", "event", "sort-by", "sort_by"):
        flat.pop(key, None)
    return flat, style


def _set_rcparams(params):
    for key, value in params.items():
        if key == "figure.figsize" and isinstance(value, (list, tuple)):
            value = tuple(value)
            params[key] = value
        _plt.rcParams[key] = value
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
    from .bench import config_param_columns, data_param_columns, data_param_value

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
        series = _resolve_x_series(df, x)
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
        groupby = _cfg.groupby_default("plot")
    groupby = _data.split_spec(_data.expand_aliases(groupby))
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


def _ecdf_median_line(ax, value, color="gray"):
    try:
        value = float(value)
    except (TypeError, ValueError):
        return
    if not math.isfinite(value):
        return
    xlog = bool(getattr(ax, "_perf_logx", False))
    if not xlog:
        try:
            xlog = ax.get_xscale() == "log"
        except Exception:
            xlog = False
    if xlog and value <= 0:
        return
    try:
        ax.axvline(
            value,
            color=color,
            linestyle=":",
            linewidth=1.0,
            alpha=0.8,
        )
    except Exception:
        pass
    try:
        ax.text(
            value,
            1,
            f"{value:g}",
            color=color,
            ha="center",
            va="bottom",
            fontsize=8,
            clip_on=False,
            transform=ax.get_xaxis_transform(),
        )
    except Exception:
        pass


def _ecdf_stat_lines(ax, values, color="gray"):
    seen = set()
    for value in values:
        try:
            number = float(value)
        except (TypeError, ValueError):
            continue
        if not math.isfinite(number) or number in seen:
            continue
        seen.add(number)
        _ecdf_median_line(ax, number, color)


def _ecdf_series_stats(series):
    return (series.min(), series.median(), series.max())


def _ecdf_medians(df, event, ax, group=None, palette=None, hue_order=None):
    try:
        values = pd.to_numeric(df[event], errors="coerce")
    except Exception:
        return
    if group is not None and group in df.columns:
        labels = list(hue_order or ())
        if not labels:
            try:
                labels = [str(v) for v in pd.unique(df[group].dropna())]
            except Exception:
                labels = []
        try:
            grouped = df[group].astype(str)
        except Exception:
            grouped = None
        stats = None
        if grouped is not None and len(labels) > 4:
            try:
                frame = pd.DataFrame(
                    {"_group": grouped.to_numpy(), "_value": values.to_numpy()}
                )
                stats = (
                    frame.groupby("_group", sort=False)["_value"]
                    .agg(["min", "median", "max"])
                    .to_dict("index")
                )
            except Exception:
                stats = None
        for label in labels:
            label = str(label)
            try:
                if stats is not None:
                    if label not in stats:
                        continue
                    entry = stats[label]
                    summary = (
                        entry.get("min"),
                        entry.get("median"),
                        entry.get("max"),
                    )
                elif grouped is not None:
                    summary = _ecdf_series_stats(values[grouped == label])
                else:
                    summary = _ecdf_series_stats(values[df[group] == label])
            except Exception:
                continue
            color = palette.get(label, "gray") if isinstance(palette, dict) else "gray"
            _ecdf_stat_lines(ax, summary, color)
        return
    try:
        summary = _ecdf_series_stats(values)
    except Exception:
        return
    _ecdf_stat_lines(ax, summary)


def _ecdf(df, event, group=_UNSET, palette=None, hue_order=None, **kw):
    out = _dist(
        df,
        event,
        _sns.ecdfplot,
        group=group,
        palette=palette,
        hue_order=hue_order,
        complementary=False,
        **kw,
    )
    ax = kw.get("ax")
    if ax is None:
        try:
            ax = _plt.gca()
        except Exception:
            ax = None
    if ax is not None:
        resolved = kw.get("hue")
        if resolved is None:
            resolved = _default_group(df, group)
        _ecdf_medians(
            df,
            event,
            ax,
            resolved,
            palette=palette,
            hue_order=hue_order,
        )
    return out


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
        ax = _plt.gca()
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


def _fast_grouped_xy(df, event, group, palette, hue_order, x, scatter, kw):
    ax = kw.pop("ax", None)
    if ax is None:
        try:
            ax = _plt.gca()
        except Exception:
            ax = None
    for key in (
        "errorbar",
        "err_style",
        "err_kws",
        "estimator",
        "n_boot",
        "seed",
        "capsize",
        "legend",
        "hue",
        "style",
        "size",
        "units",
        "weights",
        "sort",
        "orient",
    ):
        kw.pop(key, None)
    if ax is None:
        return None
    try:
        xvals = _xaxis(df, x)
    except Exception:
        xvals = range(len(df))
    try:
        xarr = np.asarray(xvals)
    except Exception:
        xarr = np.asarray(list(xvals))
    try:
        yarr = np.asarray(df[event])
    except Exception:
        yarr = np.asarray(list(df[event]))
    group_labels = None
    if group is not None and group in df.columns:
        try:
            group_labels = df[group].astype(str).to_numpy()
        except Exception:
            group_labels = None
    if group_labels is None:
        if scatter:
            ax.scatter(xarr, yarr, label=str(event), **kw)
        else:
            ax.plot(xarr, yarr, label=str(event), **kw)
        try:
            ax.set_ylabel(str(event))
        except Exception:
            pass
        return ax
    labels = list(hue_order or ())
    if not labels:
        try:
            labels = list(pd.unique(group_labels))
        except Exception:
            labels = []
    for label in labels:
        label_text = str(label)
        mask = group_labels == label_text
        if not mask.any():
            continue
        color = palette.get(label_text) if isinstance(palette, dict) else None
        options = dict(kw)
        options["label"] = label_text
        if color is not None:
            options.setdefault("color", color)
        if scatter:
            ax.scatter(xarr[mask], yarr[mask], **options)
        else:
            ax.plot(xarr[mask], yarr[mask], **options)
    try:
        ax.set_ylabel(str(event))
    except Exception:
        pass
    return ax


def _line(df, event, group=_UNSET, palette=None, hue_order=None, x=None, **kw):
    resolved = _default_group(df, group)
    fast = False
    if resolved is None:
        fast = len(df) > 2000
    elif resolved in df.columns:
        try:
            count = (
                len(hue_order)
                if hue_order is not None
                else df[resolved].nunique(dropna=False)
            )
            fast = int(count) > _LEGEND_SUPPRESS_GROUPS
        except Exception:
            fast = False
    if fast:
        try:
            return _fast_grouped_xy(
                df, event, resolved, palette, hue_order, x, False, dict(kw)
            )
        except Exception:
            pass
    return _xy(
        df,
        event,
        _sns.lineplot,
        group=group,
        palette=palette,
        hue_order=hue_order,
        x=x,
        **kw,
    )


def _scatter(df, event, group=_UNSET, palette=None, hue_order=None, x=None, **kw):
    resolved = _default_group(df, group)
    fast = False
    if resolved is None:
        fast = len(df) > 2000
    elif resolved in df.columns:
        try:
            count = (
                len(hue_order)
                if hue_order is not None
                else df[resolved].nunique(dropna=False)
            )
            fast = int(count) > _LEGEND_SUPPRESS_GROUPS
        except Exception:
            fast = False
    if fast:
        try:
            return _fast_grouped_xy(
                df, event, resolved, palette, hue_order, x, True, dict(kw)
            )
        except Exception:
            pass
    return _xy(
        df,
        event,
        _sns.scatterplot,
        group=group,
        palette=palette,
        hue_order=hue_order,
        x=x,
        **kw,
    )


def _shared_palette(df, label):
    if label is None or label not in df.columns:
        return None, None
    hue_order = list(pd.unique(df[label].astype(str)))
    if not hue_order:
        return None, None
    n = len(hue_order)
    if n <= 10:
        colors = _sns.color_palette("colorblind", n_colors=n)
    else:
        colors = _sns.color_palette("husl", n_colors=n)
    return hue_order, dict(zip(hue_order, colors))


def _notebook_shell():
    try:
        shell = getattr(builtins, "get_ipython", None)
        if shell is None:
            return None
        active = shell()
        if active is None:
            return None
        if (
            getattr(active, "kernel", None) is not None
            or "ZMQInteractiveShell" in type(active).__name__
        ):
            return active
    except Exception:
        pass
    return None


def _is_notebook_backend(backend=None):
    if backend is not None:
        candidates = [backend]
    else:
        candidates = []
        for getter in (_plt.get_backend, mpl.get_backend):
            try:
                candidates.append(getter())
            except Exception:
                pass
    return any(
        any(token in str(candidate or "").lower() for token in _NOTEBOOK_BACKEND_TOKENS)
        for candidate in candidates
    )


def _available_inches(output_path):
    if output_path is not None:
        return None
    if not sys.stdout.isatty():
        return None
    try:
        dpi = float(_plt.rcParams.get("figure.dpi", 100.0))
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
    default = _cfg.plot_config(None).get("figure.figsize")
    if default is None:
        raise ValueError("missing figure.figsize in perfconfig [plot]")
    default = (float(default[0]), float(default[1]))
    try:
        fs = _plt.rcParams.get("figure.figsize")
        if not fs or len(fs) < 2:
            fs = default
        w, h = float(fs[0]), float(fs[1])
    except Exception:
        w, h = default
    if math.isnan(w) or math.isnan(h) or w <= 0 or h <= 0:
        w, h = default
    return w, h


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
            if math.isnan(w) or math.isnan(h) or w <= 0 or h <= 0:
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
    ax.set_axisbelow(True)
    spines = getattr(ax, "spines", None) or {}
    for spine in ("top", "right"):
        if spine not in spines:
            continue
        try:
            visible = bool(_plt.rcParams.get(f"axes.spines.{spine}", True))
        except Exception:
            visible = True
        spines[spine].set_visible(visible)
    try:
        grid = bool(_plt.rcParams.get("axes.grid", False))
    except Exception:
        grid = False
    if not grid:
        try:
            ax.grid(False)
        except Exception:
            pass
        return
    kwargs = {}
    for key, name in (
        ("grid.color", "color"),
        ("grid.linestyle", "linestyle"),
        ("grid.alpha", "alpha"),
        ("grid.linewidth", "linewidth"),
    ):
        try:
            kwargs[name] = _plt.rcParams[key]
        except Exception:
            continue
    try:
        ax.grid(True, **kwargs)
    except Exception:
        try:
            ax.grid(True)
        except Exception:
            pass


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
    setattr(figure, "_perf_legend_frames", True)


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


def _legend_kwargs(ncol=1, fontsize="medium"):
    return {
        "title": None,
        "fontsize": fontsize,
        "ncol": ncol,
        "frameon": False,
        "borderaxespad": 0.0,
        "borderpad": 0.4,
        "handlelength": 1.6,
        "handletextpad": 0.4,
    }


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


def _shorten_legend_label(text, max_chars):
    text = str(text)
    if max_chars <= 0:
        return ""
    if len(text) <= max_chars:
        return text
    if max_chars <= 3:
        return text[:max_chars]
    if max_chars <= 12:
        return text[: max_chars - 3] + "..."
    keep = max_chars - 3
    head = (keep + 1) // 2
    tail = keep - head
    return text[:head] + "..." + (text[-tail:] if tail else "")


def _fit_legend_below(
    fig,
    handles,
    labels,
    ncol,
    width_in,
    dpi,
    max_width,
    max_height,
):
    labels = [str(label) for label in labels]
    if not labels:
        return None, None, ncol, "medium", labels
    legend_budget = max(0.4, max_height * 0.55) if max_height else None
    max_width_px = (max_width if max_width else width_in) * dpi * 0.98
    n = len(labels)
    renderer_holder = {}

    def _renderer():
        if "value" not in renderer_holder:
            renderer_holder["value"] = _layout_renderer(fig)
        return renderer_holder["value"]

    skip_estimate = n > _LEGEND_SUPPRESS_GROUPS
    for fontsize in (10, 9, 8, 7, 6):
        char_px = max(3.0, 6.5 * fontsize / 10.0 * dpi / 100.0)
        for columns in range(1, min(n, 8) + 1):
            if skip_estimate and legend_budget is not None:
                rows_est = (n + columns - 1) // columns
                row_h_est = fontsize * 1.45 / 72.0
                if rows_est * row_h_est > legend_budget * 1.2:
                    continue
            col_px = (max_width_px - (columns - 1) * 20.0) / columns
            max_chars = int((col_px - 50.0) / char_px)
            if max_chars < 4:
                continue
            fitted = [_shorten_legend_label(label, max_chars) for label in labels]
            leg = fig.legend(
                handles,
                fitted,
                loc="lower left",
                bbox_to_anchor=(0.0, 0.0),
                **_legend_kwargs(ncol=columns, fontsize=fontsize),
            )
            try:
                renderer = _renderer()
                bbox = leg.get_window_extent(renderer)
            except Exception:
                bbox = None
            if bbox is None:
                return leg, None, columns, fontsize, fitted
            if max_width and bbox.width > max_width * dpi:
                try:
                    leg.remove()
                except Exception:
                    pass
                continue
            if legend_budget is None or bbox.height / dpi <= legend_budget:
                return leg, bbox, columns, fontsize, fitted
            try:
                leg.remove()
            except Exception:
                pass
    max_entries = n
    columns = min(n, 8)
    fontsize = 6
    if legend_budget is not None:
        probe = fig.legend(
            handles[:1],
            [labels[0]],
            loc="lower left",
            bbox_to_anchor=(0.0, 0.0),
            **_legend_kwargs(ncol=columns, fontsize=fontsize),
        )
        try:
            renderer = _renderer()
            probe_bbox = probe.get_window_extent(renderer)
            row_h = max(1.0, float(probe_bbox.height) / dpi)
            rows = max(1, int(legend_budget / row_h))
            max_entries = max(1, rows * columns - 1)
        except Exception:
            max_entries = max(1, columns)
        finally:
            try:
                probe.remove()
            except Exception:
                pass
    if max_entries < n:
        kept = labels[: max(1, max_entries)]
        summary = f"... (+{n - len(kept)} more)"
        fitted = kept + [summary]
        used_handles = list(handles[: len(kept)]) + [handles[-1]]
    else:
        fitted = labels
        used_handles = list(handles)
    char_px = max(3.0, 6.5 * fontsize / 10.0 * dpi / 100.0)
    col_px = (max_width_px - (columns - 1) * 20.0) / columns
    max_chars = max(4, int((col_px - 50.0) / char_px))
    fitted = [_shorten_legend_label(label, max_chars) for label in fitted]
    leg = fig.legend(
        used_handles,
        fitted,
        loc="lower left",
        bbox_to_anchor=(0.0, 0.0),
        **_legend_kwargs(ncol=columns, fontsize=fontsize),
    )
    try:
        renderer = _renderer()
        bbox = leg.get_window_extent(renderer)
    except Exception:
        bbox = None
    return leg, bbox, columns, fontsize, fitted


def _move_legend_below(fig, handles, labels, max_width=None, max_height=None):
    try:
        for old in list(fig.legends):
            try:
                old.remove()
            except Exception:
                pass
    except Exception:
        pass
    _tight_layout(fig)
    positions = []
    try:
        axes = list(getattr(fig, "axes", []) or [])
    except TypeError:
        axes = []
    for ax in axes:
        try:
            bounds = ax.get_position().bounds
            x0, y0, width, height = (float(value) for value in bounds)
        except (TypeError, ValueError):
            continue
        positions.append((ax, (x0, y0, width, height)))
    try:
        width_in, height_in = (float(v) for v in fig.get_size_inches())
    except Exception:
        width_in, height_in = 10.0, 5.0
    try:
        dpi = float(fig.dpi)
    except Exception:
        dpi = 100.0
    if dpi <= 0:
        dpi = 100.0
    try:
        max_width = float(max_width) if max_width is not None else None
    except (TypeError, ValueError):
        max_width = None
    try:
        max_height = float(max_height) if max_height is not None else None
    except (TypeError, ValueError):
        max_height = None
    if max_width is not None and max_width <= 0:
        max_width = None
    if max_height is not None and max_height <= 0:
        max_height = None
    ncol = _legend_below_ncol(fig, labels)
    leg = None
    bbox = None
    fontsize = "medium"
    legend_labels = [str(label) for label in labels]
    limited = max_width is not None or max_height is not None
    if limited:
        try:
            leg, bbox, ncol, fontsize, legend_labels = _fit_legend_below(
                fig,
                handles,
                labels,
                ncol,
                width_in,
                dpi,
                max_width,
                max_height,
            )
        except Exception:
            leg = None
            bbox = None
    if leg is None:
        fontsize = "medium"
        legend_labels = [str(label) for label in labels]
        try:
            fig_w_px = float(fig.get_size_inches()[0] * fig.dpi)
        except Exception:
            fig_w_px = 640.0
        if max_width is not None:
            fig_w_px = min(fig_w_px, max_width * dpi)
        while True:
            leg = fig.legend(
                handles,
                legend_labels,
                loc="lower left",
                bbox_to_anchor=(0.0, 0.0),
                **_legend_kwargs(ncol=ncol, fontsize=fontsize),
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
            next_ncol = ncol - 1
            if len(legend_labels) > _LEGEND_SUPPRESS_GROUPS:
                try:
                    needed = int(ncol * bbox.width / max(1.0, fig_w_px * 0.96)) + 1
                    if needed < ncol:
                        next_ncol = max(1, min(ncol - 1, needed))
                except Exception:
                    next_ncol = ncol - 1
            ncol = next_ncol
    extra_height = 0.0
    if _ascii_canvas(fig):
        extra_height = _ascii_legend_height(fig, labels) * height_in
    extra_width = 0.0
    try:
        extra_height = max(extra_height, float(bbox.height) / dpi)
        extra_width = max(0.0, float(bbox.width) / dpi - width_in + 0.1)
    except (TypeError, ValueError, AttributeError):
        pass
    extra_height += 0.1
    new_width = width_in + extra_width
    new_height = height_in + extra_height
    shrink = False
    if max_width is not None:
        new_width = min(new_width, max_width)
    if max_height is not None and new_height > max_height:
        new_height = max_height
        shrink = True
    if new_width <= 0 or new_height <= 0:
        return leg
    try:
        fig.set_size_inches(new_width, new_height)
    except Exception:
        return leg
    for ax, (x0, y0, width, height) in positions:
        try:
            if shrink:
                scale_x = new_width / width_in if width_in > 0 else 1.0
                vertical = max(0.0, new_height - extra_height)
                scale_y = vertical / height_in if height_in > 0 else 0.0
                ax.set_position(
                    [
                        x0 * scale_x,
                        (extra_height + y0 * height_in * scale_y) / new_height,
                        width * scale_x,
                        height * height_in * scale_y / new_height,
                    ]
                )
            else:
                ax.set_position(
                    [
                        (
                            x0 * width_in / new_width
                            if new_width >= width_in
                            else x0 * new_width / width_in
                        ),
                        (y0 * height_in + extra_height) / new_height,
                        (
                            width * width_in / new_width
                            if new_width >= width_in
                            else width * new_width / width_in
                        ),
                        height * height_in / new_height,
                    ]
                )
        except Exception:
            continue
    return leg


def _proxy_legend_entries(extras, hue_order, palette):
    labels = []
    seen = set()
    for extra in extras.values():
        for name in extra.get("hue_order") or ():
            text = str(name)
            if text not in seen:
                seen.add(text)
                labels.append(text)
    for name in hue_order or ():
        text = str(name)
        if text not in seen:
            seen.add(text)
            labels.append(text)
    entries = {}
    for index, text in enumerate(labels):
        color = None
        if isinstance(palette, dict):
            color = palette.get(text)
        if color is None:
            color = f"C{index % 10}"
        entries[text] = Line2D([], [], color=color, linewidth=1.5)
    return entries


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


def _single_legend(fig, axes, hue_order=None, entries=None, max_size=None):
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
    if _ascii_canvas(fig) and len(labels) > _ASCII_LEGEND_MAX:
        try:
            setattr(fig, "_perf_ascii_legend", list(labels))
        except Exception:
            pass
        return 0
    if max_size is not None:
        try:
            max_width, max_height = max_size
        except Exception:
            max_width = max_height = None
        moved = _move_legend_below(
            fig,
            handles,
            labels,
            max_width=max_width,
            max_height=max_height,
        )
    else:
        moved = _move_legend_below(fig, handles, labels)
    if moved is None:
        return 0
    return len(labels)


def _resolve_plot_paths(output, type_groups):

    names = ["+".join(g) for g in type_groups]
    base = Path(str(output))
    if base.suffix.lower() in _IMAGE_EXTS:
        if len(names) == 1:
            return [base]
        return [base.with_name(f"{base.stem}_{n}{base.suffix}") for n in names]
    return [base / f"{n}.png" for n in names]


def _ascii_legend_lines(fig):
    labels = getattr(fig, "_perf_ascii_legend", None) or []
    if not labels:
        return []
    return ["", "legend:", *(f"  - {label}" for label in labels)]


def _append_ascii_legend(fig, path):
    lines = _ascii_legend_lines(fig)
    if not lines:
        return
    try:
        with open(path, "a", encoding="utf-8") as handle:
            handle.write("\n".join(lines) + "\n")
    except OSError:
        pass


def _print_ascii_legend(fig):
    if not _ascii_canvas(fig):
        return
    lines = _ascii_legend_lines(fig)
    if lines:
        print("\n".join(lines), flush=True)


def _save_ascii_fig(fig, path):
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        try:
            _ascii_prepare(fig)
            FigureCanvasAscii(fig).print_txt(str(path))
        except Exception:
            printer = getattr(getattr(fig, "canvas", None), "print_txt", None)
            if printer is None:
                raise
            printer(str(path))
        _append_ascii_legend(fig, path)
    finally:
        try:
            _plt.close(fig)
        except Exception:
            pass
    return str(path)


def _save_fig(fig, path):
    suffix = path.suffix.lower()
    if suffix not in _IMAGE_EXTS:
        ascii_canvas = _ascii_canvas(fig)
        try:
            ascii_canvas = ascii_canvas or _is_ascii_backend(_plt.get_backend())
        except Exception:
            pass
        if ascii_canvas:
            return _save_ascii_fig(fig, path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path)
    try:
        _plt.close(fig)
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
    setattr(AsciiCanvas, "_perf_bounds_guard", True)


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
        _plt.show()
        _print_ascii_legend(fig)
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


def _window_backend(mpl_module):
    try:
        current = mpl_module.get_backend()
    except Exception:
        current = ""
    if _is_window_backend(current):
        return current
    candidates = []
    for name in ("qtagg", "tkagg", "gtk4agg", "gtk3agg", "wxagg", "macosx"):
        if name not in candidates:
            candidates.append(name)
    try:
        candidates.extend(getattr(rcsetup, "interactive_bk", ()))
    except Exception:
        pass
    for name in candidates:
        if not _is_window_backend(name) or not _window_backend_available(name):
            continue
        try:
            mpl_module.use(name, force=True)
            selected = mpl_module.get_backend()
        except Exception:
            continue
        if _is_window_backend(selected):
            return selected
    try:
        default = mpl_module.rcParamsDefault.get("backend")
    except Exception:
        default = None
    if _is_window_backend(default):
        return default
    return current or "agg"


def _backend_name(mpl_module, backend):
    text = str(backend).strip()
    if text.lower() in ("window", "gui"):
        return _window_backend(mpl_module)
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
        raw[6] = list(raw[6])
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


def _auto_backend(mpl_module, current=None):
    try:
        current = mpl_module.get_backend() if current is None else current
    except Exception:
        current = ""
    if _is_notebook_backend(current):
        return current
    if not current or _is_agg_backend(current):
        shell = _notebook_shell()
        if shell is not None:
            try:
                shell.enable_matplotlib("inline")
                selected = mpl_module.get_backend()
            except Exception:
                selected = None
            if selected is not None:
                return selected
            return current or "Agg"
    if os.environ.get("MPLBACKEND"):
        return mpl_module.get_backend()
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
            mpl_module.use(name, force=True)
            return mpl_module.get_backend()
        except Exception:
            continue
    try:
        return mpl_module.get_backend()
    except Exception:
        return None


def _ensure_backend(backend=None):
    text = "" if backend is None else str(backend).strip()
    if text.lower() not in _BACKEND_AUTO:
        target = _backend_name(mpl, text)
        try:
            current = mpl.get_backend()
        except Exception:
            current = None
        if current is not None and str(current).lower() == str(target).lower():
            return current
        try:
            mpl.use(target, force=True)
        except Exception as ex:
            raise ValueError(f"cannot use matplotlib backend {backend!r}: {ex}") from ex
        return mpl.get_backend()
    return _auto_backend(mpl)
