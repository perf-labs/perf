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
import io
import math
import os
import re
import stat
import string
import subprocess
import sys
import warnings
from pathlib import Path

import meteorjson as orjson
import pandas as pd
import tabulate

from . import cfg as _cfg
from .core.elf import region
from .core.pmc import (
    _is_duration_event,
    _split_list,
    dumps_json_bytes,
    one_line,
)
from .util import (
    bench_code,
    parse_code,
    parse_option_value,
    parse_value,
    split_after_dashes,
    target_text,
)


def split_spec(value):
    return _split_list(value, expand=False)


__all__ = [
    "add_output_argument",
    "add_sort_argument",
    "apply_filter",
    "apply_sort",
    "bench_code",
    "data_columns",
    "derived_metrics",
    "emit_json",
    "envelope_frame",
    "eval_events",
    "expand_aliases",
    "expand_auto",
    "expand_names",
    "format_duration",
    "format_frame",
    "format_number",
    "format_table",
    "format_trace_table",
    "generic_frame",
    "is_compare_frame",
    "is_duration_col",
    "is_record",
    "json_frame",
    "load",
    "loads_json",
    "merge_envelope_data",
    "metric_columns",
    "metrics",
    "parse",
    "parse_code",
    "parse_option_value",
    "parse_value",
    "print_table",
    "query",
    "quote_columns",
    "region",
    "resolve_groupby",
    "samples",
    "split_after_dashes",
    "split_spec",
    "stdin_is_pipe",
    "strip_run_id",
    "table_to_df",
    "target_text",
    "to_float",
    "with_output",
    "write_json_text",
]

_FIELDS = "comm,pid,time,period,event,ip,sym,dso"
_CONFIG_PREFIX = "config."
_DATA_BUCKETS = ("regs", "mem")
_DATA_PREFIX = "data."
_IDENTITY_COLUMNS = ("file", "name", "mode")
_NON_METRIC_COLUMNS = frozenset(
    {
        *_IDENTITY_COLUMNS,
        "samples",
        "iteration",
        "iterations",
        "operations",
        "threads",
        "tid",
        "time",
        "address",
        "size",
        "index",
        "depth",
        "pid",
        "ip",
    }
)
_WILDCARDS = ("*", "?")
_TABLE_EXTS = frozenset({".txt", ".tsv", ".csv"})
_SOURCE_COL = "__source__"
_PERFILE1 = b"PERFILE1"
_PERFILE2 = b"PERFILE2"
_BASELINE_TMP = "__perf_base"
_BASELINE_RE = re.compile(
    r"""(['"])(?P<key>.+?)\1\s*\.\s*(?P<metric>[A-Za-z_][A-Za-z0-9_\-/]*)"""
)
_SAMPLE_RE = re.compile(
    r"^\s*(?P<comm>.*?)\s+(?P<pid>-?\d+)\s+"
    r"(?P<time>\S+?):?\s+(?P<period>\d+)\s+"
    r"(?P<event>\S+?):?\s+(?P<ip>[0-9a-fA-F]+)\s*(?P<tail>.*)$"
)
_MEMBERSHIP_RE = re.compile(
    r"(?P<value>[-+]?(?:0x[0-9a-fA-F]+|(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?))"
    r"(?![\w.])"
    r"\s+in\s+(?P<column>`[^`]+`|[A-Za-z_][A-Za-z_0-9.]*)"
)
_STRING_RE = re.compile(r"""('[^']*'|"[^"]*")""")
_FIELD_PATTERNS = {
    "comm": r"(?P<comm>.+?)",
    "pid": r"(?P<pid>-?\d+)",
    "tid": r"(?P<tid>-?\d+)",
    "cpu": r"(?P<cpu>\d+)",
    "time": r"(?P<time>\S+?)",
    "period": r"(?P<period>\d+)",
    "event": r"(?P<event>\S+?)",
    "ip": r"(?P<ip>[0-9a-fA-F]+)",
    "sym": r"(?P<sym>.+?)",
    "dso": r"(?P<dso>\([^)]*\)|\S+)",
}
_TABLE_EMPTY = frozenset({"", "-", "nan", "none", "nat", "null"})
_DURATION_SCALE = {"ns": 1.0, "us": 1e3, "ms": 1e6, "s": 1e9}
_DURATION_RE = re.compile(r"^([-+]?(\d+(?:\.\d*)?|\.\d+))(ns|us|ms|s)$")
_DURATION_SCORE_RE = re.compile(r"[-+]?\d*\.?\d+(?:[eE][-+]?\d+)?(?:ns|us|ms|s)")
_MARKDOWN_ESCAPES = str.maketrans(
    {
        "\\": "\\\\",
        "`": "\\`",
        "~": "\\~",
        "^": "\\^",
        "$": "\\$",
        "|": "\\|",
    }
)
_MARKDOWN_PUNCTUATION = frozenset(string.punctuation)
_AUTO_TOKEN_RE = re.compile(r"(?<![A-Za-z0-9_.-])auto(?![A-Za-z0-9_.-])")
_AUTO_SUFFIX_RE = re.compile(r"^\s*auto\s*/\s*([A-Za-z_][A-Za-z0-9_.-]*)\s*$")

tabulate.PRESERVE_WHITESPACE = True
tabulate.MIN_PADDING = 0


def envelope_frame(payload):
    output = payload.get("output") or []
    shared = payload.get("shared") or {}
    flat_shared = _envelope_columns(shared) if shared else {}
    if not output:
        if not flat_shared:
            return pd.DataFrame()
        try:
            return pd.DataFrame([flat_shared])
        except Exception:
            return pd.DataFrame()
    try:
        nested_cache = {}
        flat_rows = [_envelope_columns(row, nested_cache) for row in output]
    except Exception:  # pragma: no cover
        flat_rows = []
        for row in output:
            try:
                flat_rows.append(_envelope_columns(row))
            except Exception:
                continue
    try:
        df = pd.DataFrame(flat_rows)
    except Exception:
        columns: dict = {}
        rows = 0
        for row in flat_rows:
            rows += 1
            seen = set()
            for name, value in (row or {}).items():
                col = columns.get(name)
                if col is None:
                    if rows > 1:
                        columns[name] = [None] * (rows - 1)
                        col = columns[name]
                    else:
                        col = columns[name] = []
                col.append(value)
                seen.add(name)
            if len(seen) != len(columns):
                for name, col in columns.items():
                    if name not in seen:
                        col.append(None)
        try:
            df = pd.DataFrame(columns)
        except Exception:
            return pd.DataFrame()
    if flat_shared:
        try:
            n = len(df)
        except Exception:
            n = 0
        missing = {k: v for k, v in flat_shared.items() if k not in df.columns}
        if missing:
            try:
                if n:
                    extra = pd.DataFrame(missing, index=df.index)
                else:
                    extra = pd.DataFrame({k: pd.Series(dtype=object) for k in missing})
                df = pd.concat([df, extra], axis=1)
            except Exception:  # pragma: no cover
                columns = {}
                for k, v in missing.items():
                    try:
                        if n == 0:
                            columns[k] = pd.Series(dtype=object)
                        elif isinstance(v, pd.Series):
                            columns[k] = v.reindex(df.index)
                        elif isinstance(v, dict):
                            columns[k] = pd.Series(v).reindex(df.index)
                        elif isinstance(v, (list, tuple)):
                            if len(v) != n:
                                continue
                            columns[k] = pd.Series(list(v), index=df.index)
                        else:
                            columns[k] = pd.Series([v] * n, index=df.index)
                    except Exception:
                        continue
                if columns:
                    try:
                        df = pd.concat(
                            [df, pd.DataFrame(columns, index=df.index)], axis=1
                        )
                    except Exception:
                        pass
    return df


def json_frame(payload):
    if isinstance(payload, pd.DataFrame):
        return payload
    if isinstance(payload, dict):
        frame = _json_split_frame(payload)
        if frame is not None:
            return frame
        frame = _json_dict_frame(payload)
        if frame is not None:
            return frame
        values = list(payload.values())
        if values and all(isinstance(v, (list, tuple)) for v in values):
            lengths = {len(v) for v in values}
            if len(lengths) > 1:
                return pd.DataFrame()
        found = []
        _json_tables(payload, found)
        for table in found:
            try:
                frame = pd.DataFrame(table)
            except Exception:
                continue
            if not frame.empty:
                return frame
        try:
            frame = pd.json_normalize(payload)
        except Exception:
            frame = None
        if frame is not None and not frame.empty:
            return frame
        try:
            return pd.DataFrame([payload])
        except Exception:
            return pd.DataFrame()
    if isinstance(payload, (list, tuple)):
        if not payload:
            return pd.DataFrame()
        try:
            return pd.DataFrame(payload)
        except Exception:
            return pd.DataFrame()
    try:
        return pd.DataFrame(payload)
    except Exception:
        return pd.DataFrame()


def loads_json(text):
    return orjson.loads(text)


def is_record(path):
    if isinstance(path, str):
        path = Path(path)
    try:
        with path.open("rb") as f:
            return f.read(8) in (_PERFILE1, _PERFILE2)
    except (OSError, ValueError, TypeError, AttributeError):
        return False


def samples(path, bin=None, fields=_FIELDS):
    bin = bin or _system_perf()
    if not bin:
        raise RuntimeError(
            "system perf not found; install linux-tools to read perf.data files"
        )
    proc = subprocess.run(
        [
            bin,
            "script",
            "-i",
            str(path),
            "-F",
            ",".join(fields) if isinstance(fields, (list, tuple)) else fields,
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode:
        raise RuntimeError(
            f"`perf script -i {path}` failed: "
            f"{proc.stderr.strip() or proc.stdout.strip()}"
        )
    return _parse_lines(proc.stdout, fields)


def metrics(df, events=None):
    if "event" not in df.columns or "period" not in df.columns:
        return df
    if events is None:
        events = list(pd.unique(df["event"]))
    else:
        have = set(pd.unique(df["event"]))
        events = [e for e in events if e in have]
    if not events:
        return df
    keys = [c for c in df.columns if c not in ("event", "period")]
    if not keys:
        return df
    wide = df.pivot_table(index=keys, columns="event", values="period", aggfunc="sum")
    return wide.reset_index()[keys + [c for c in wide.columns if c in events]]


def quote_columns(df, expr):
    expr = str(expr)
    try:
        names = [
            str(c)
            for c in df.columns
            if isinstance(c, str) and c and not c.isidentifier() and c in expr
        ]
    except Exception:
        return expr
    if not names:
        return expr
    names.sort(key=len, reverse=True)
    pattern = re.compile(
        r"(?<![A-Za-z0-9_.])"
        r"(" + "|".join(re.escape(name) for name in names) + r")"
        r"(?![A-Za-z0-9_.])"
    )

    def _quote_segment(text):
        return pattern.sub(lambda match: f"`{match.group(1)}`", text)

    out = []
    for part in re.split(r"(`[^`]*`|'[^']*'|\"[^\"]*\")", expr):
        if len(part) >= 2 and part[0] == part[-1] and part[0] in "`'\"":
            out.append(part)
        else:
            out.append(_quote_segment(part))
    return "".join(out)


def query(df, expression):
    expr = quote_columns(df, expression)
    expr, local = _memberships(df, expr)
    return df.query(expr, engine="python", local_dict=local)


def parse(paths, bin=None):
    frames = []
    for path in paths:
        df = samples(path, bin)
        if df.empty:
            continue
        df = df.copy()
        df["file"] = Path(path).name
        try:
            cols = ["file"] + [c for c in df.columns if c != "file"]
            df = df[cols]
        except Exception:
            pass
        frames.append(df)
    if frames:
        return metrics(pd.concat(frames, ignore_index=True))
    return pd.DataFrame(columns=["file"] + _FIELDS.split(","))


def is_duration_col(column):
    return _is_duration_event(str(column).split("/", 1)[0])


def table_to_df(text):
    lines = str(text).splitlines()
    while lines and not lines[0]:
        lines.pop(0)
    while lines and not lines[-1]:
        lines.pop()
    if not lines:
        return pd.DataFrame()
    header = lines[0]
    if header.lstrip().startswith("|"):
        return _read_markdown(lines)
    if "," in header or "\t" in header:
        return _read_delimited(lines, header)
    return _read_fixed(lines, header)


def write_json_text(text, *, stdout=None):
    print(text, file=stdout, flush=True)


def emit_json(payload, *, indent=2, stdout=None):
    write_json_text(dumps_json_bytes(payload, indent=indent).decode(), stdout=stdout)


def add_output_argument(parser, *, help_text=None):
    parser.add_argument(
        "--output",
        dest="output",
        default=None,
        metavar="FILE",
        help=help_text
        or "write the output to FILE instead of stdout (`-` means stdout)",
    )


def add_sort_argument(parser, *, help_text=None, default=None):
    parser.add_argument(
        "--sort-by",
        dest="sort_by",
        default=default,
        metavar="COLS",
        help=help_text
        or "sort rows by column(s), comma-separated; prefix a column with `+` "
        "(ascending) or `-` (descending), e.g. --sort-by=+diff or "
        "--sort-by=-name,+diff (columns without a prefix sort ascending)",
    )


def with_output(fn):
    @functools.wraps(fn)
    def wrapped(args, *a, **kw):
        output = getattr(args, "output", None)
        target = "" if output in (None, True, False) else str(output).strip()
        if target in ("", "-"):
            return fn(args, *a, **kw)
        file = Path(target)
        try:
            file.parent.mkdir(parents=True, exist_ok=True)
            handle = file.open("w", encoding="utf-8")
        except OSError as ex:
            raise SystemExit(f"cannot write --output {str(file)!r}: {ex}") from ex
        with handle, contextlib.redirect_stdout(handle):
            return fn(args, *a, **kw)

    return wrapped


def to_float(value):
    try:
        if pd.isna(value):
            return None
    except (TypeError, ValueError):
        pass
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def format_duration(value):
    ns = to_float(value)
    if ns is None:
        try:
            float(value)
            return ""
        except (TypeError, ValueError):
            return "" if _blank(value) else str(value)
    return _format_duration_ns(ns)


def format_number(value):
    number = to_float(value)
    if number is None:
        try:
            float(value)
            return ""
        except (TypeError, ValueError):
            return "" if _blank(value) else str(value)
    return f"{number:.2f}"


def _is_state_col(column):
    name = str(column)
    return name.startswith(("data.", "data[", "mem-"))


def _format_state_values(values):
    out = []
    for value in values:
        if value is None or (isinstance(value, float) and pd.isna(value)):
            out.append("")
            continue
        if isinstance(value, str):
            out.append(value)
            continue
        items = value if isinstance(value, (list, tuple)) else [value]
        cells = []
        for item in items:
            try:
                cells.append(str(int(item)) if float(item).is_integer() else str(item))
            except (TypeError, ValueError):
                cells.append(str(item))
        out.append(f"[{', '.join(cells)}]")
    return out


def format_table(df, plain_columns=None):
    out = df.copy()
    char_addrs = _data_char_addrs(df)
    for column in out.columns:
        if char_addrs and _data_column_addr(column) in char_addrs:
            try:
                out[column] = out[column].map(_format_char)
            except Exception:  # pragma: no cover
                out[column] = [_format_char(value) for value in out[column]]
            continue
        if _is_state_col(column):
            out[column] = _format_state_values(out[column].tolist())
            continue
        plain = (
            column in plain_columns
            if plain_columns is not None
            else _is_plain_series(out[column])
        )
        if plain and (plain_columns is not None or not is_duration_col(column)):
            try:
                if _is_bool_series(out[column]):
                    out[column] = (
                        out[column].map({True: "True", False: "False"}).fillna("")
                    )
                    continue
            except Exception:
                pass
            continue
        if is_duration_col(column):
            try:
                out[column] = _format_duration_values(out[column])
            except Exception:
                out[column] = [format_duration(v) for v in out[column]]
            continue
        try:
            if _is_bool_series(out[column]):
                out[column] = out[column].map({True: "True", False: "False"}).fillna("")
                continue
        except Exception:
            pass
        try:
            if pd.api.types.is_numeric_dtype(out[column]):
                try:
                    out[column] = _format_number_values(out[column])
                except Exception:
                    out[column] = [format_number(v) for v in out[column]]
        except Exception:
            pass
    try:
        out = out.where(pd.notna(out), "")
    except Exception:
        pass
    return out


def format_trace_table(df):
    return format_frame(df)


def print_table(df, max_rows=None, formatter=None):
    try:
        total = len(df)
    except Exception:
        total = 0
    if max_rows is not None:
        try:
            if total > max_rows:
                df = df.head(max_rows)
        except Exception:
            pass
    try:
        frame = (formatter or format_table)(df)
    except Exception:
        frame = df
    try:
        print(flush=True)
        _write_frame(frame)
    except Exception:
        try:
            print(frame.to_string(index=False), flush=True)
        except Exception:
            print(str(frame), flush=True)


def expand_aliases(value):
    if isinstance(value, str):
        return _cfg.expand_perfconfig_aliases(value) if "@" in value else value
    if isinstance(value, tuple):
        return tuple(expand_aliases(item) for item in value)
    if isinstance(value, list):
        return [expand_aliases(item) for item in value]
    if isinstance(value, (set, frozenset)):
        return type(value)(expand_aliases(item) for item in value)
    return value


def expand_names(df, names, pool=None):
    names = [str(n) for n in names or []]
    if not any(any(w in n for w in _WILDCARDS) for n in names):
        return list(dict.fromkeys(names))
    columns = (
        [c for c in df.columns if c != _SOURCE_COL] if pool is None else list(pool)
    )
    out = []
    for name in names:
        if any(w in name for w in _WILDCARDS):
            found = [c for c in columns if c not in out and _match(name, c)]
            if found:
                out.extend(found)
                continue
        if name not in out:
            out.append(name)
    return out


def _bool_like_column(df, column):
    try:
        if pd.api.types.is_bool_dtype(df[column]):
            return True
    except Exception:
        pass
    try:
        values = df[column].dropna().tolist()
    except Exception:
        return False
    if not values:
        return False
    texts = {str(value).strip().lower() for value in values}
    return texts <= {"true", "false"}


def _auto_metric_columns(df):
    try:
        columns = list(metric_columns(df))
    except Exception:
        columns = []
    base = [column for column in columns if "/" not in str(column)]
    if base:
        return base
    if columns:
        return columns
    fallback = []
    bools = []
    try:
        names = list(df.columns)
    except Exception:
        return fallback
    for column in names:
        name = str(column)
        if name.startswith(("data.", "config.")):
            continue
        if name in _NON_METRIC_COLUMNS or "/" in name:
            continue
        try:
            if _is_numeric(df, column):
                fallback.append(column)
                continue
        except Exception:
            continue
        if _bool_like_column(df, column):
            bools.append(column)
    return fallback or bools


def expand_auto(df, names):
    if names is None:
        return []
    if isinstance(names, str):
        tokens = [names]
    else:
        try:
            tokens = list(names)
        except TypeError:
            tokens = [names]
    tokens = [token for token in tokens if token is not None]
    if not any(
        isinstance(token, str) and _AUTO_TOKEN_RE.search(token) for token in tokens
    ):
        return tokens
    auto_metrics = _auto_metric_columns(df)
    out = []
    for token in tokens:
        if not (isinstance(token, str) and _AUTO_TOKEN_RE.search(token)):
            if token not in out:
                out.append(token)
            continue
        if not auto_metrics:
            continue
        match = _AUTO_SUFFIX_RE.match(token)
        if match and match.group(1) not in df.columns:
            token_for_expansion = "auto"
        else:
            token_for_expansion = token
        for metric in auto_metrics:
            metric = str(metric)
            suffix = match.group(1) if match else None
            if suffix and metric.endswith(f"/{suffix}"):
                candidate = metric
            else:
                candidate = _AUTO_TOKEN_RE.sub(
                    lambda _m, m=metric: m, token_for_expansion
                )
            if candidate not in out:
                out.append(candidate)
    return out


def data_columns(df):
    return [c for c in df.columns if str(c).startswith("data.")]


def is_compare_frame(df):
    try:
        columns = {str(column) for column in df.columns}
    except Exception:
        return False
    if not {"baseline", "challenger", "event"} <= columns:
        return False
    return bool(
        columns
        & {
            "diff",
            "p_value",
            "p_adjusted",
            "significant",
            "equivalent",
            "proven",
            "status",
        }
    )


def _metric_columns_for_key(key):
    columns, dtypes, index_names = key
    index = set(index_names)
    found = []
    for column, dtype in zip(columns, dtypes):
        if str(column).startswith(("data.", "config.")):
            continue
        if str(column) in _NON_METRIC_COLUMNS or str(column) in index:
            continue
        try:
            if _is_float_dtype(dtype):
                found.append(column)
        except Exception:
            continue
    return tuple(found)


def _is_float_dtype(dtype):
    return bool(pd.api.types.is_float_dtype(dtype))


def _is_numeric_dtype(dtype):
    try:
        if pd.api.types.is_bool_dtype(dtype):
            return False
        return bool(pd.api.types.is_numeric_dtype(dtype))
    except Exception:
        return False


@functools.cache
def _metric_columns_cached(key):
    return _metric_columns_for_key(key)


def _metric_columns_uncached(df):
    try:
        index_names = {str(name) for name in (df.index.names or []) if name is not None}
    except Exception:
        index_names = set()
    columns = []
    for column in df.columns:
        if str(column).startswith(("data.", "config.")):
            continue
        if str(column) in _NON_METRIC_COLUMNS or str(column) in index_names:
            continue
        try:
            if _is_metric_series(df[column]):
                columns.append(column)
        except Exception:
            continue
    return columns


def metric_columns(df):
    key = _metric_cache_key(df)
    if key is not None:
        return list(_metric_columns_cached(key))
    return _metric_columns_uncached(df)


metric_columns.cache_clear = _metric_columns_cached.cache_clear
metric_columns.cache_info = _metric_columns_cached.cache_info


def _derived_metrics_for_key(key):
    columns, dtypes, _index_names = key
    numeric = {
        column: _is_numeric_dtype(dtype) for column, dtype in zip(columns, dtypes)
    }
    base = _metric_columns_cached(key)
    numeric_base = [
        c for c in base if numeric.get(c) and c not in ("operations", "threads")
    ]
    derived = []
    if numeric.get("operations"):
        derived.extend(f"{column}/operations" for column in numeric_base)
    if numeric.get("threads"):
        derived.extend(f"{column}/threads" for column in numeric_base)
    if numeric.get("operations") and numeric.get("threads"):
        derived.extend(f"{column}/operations/threads" for column in numeric_base)
    if numeric.get("cycles") and numeric.get("instructions"):
        derived.append("instructions/cycles")
    return tuple(derived)


@functools.cache
def _derived_metrics_cached(key):
    return _derived_metrics_for_key(key)


def _derived_metrics_uncached(df):
    try:
        numeric = {c: _is_numeric(df, c) for c in df.columns}
    except Exception:
        return []
    base = metric_columns(df)
    numeric_base = [
        c for c in base if numeric.get(c) and c not in ("operations", "threads")
    ]
    derived = []
    if numeric.get("operations"):
        derived.extend(f"{column}/operations" for column in numeric_base)
    if numeric.get("threads"):
        derived.extend(f"{column}/threads" for column in numeric_base)
    if numeric.get("operations") and numeric.get("threads"):
        derived.extend(f"{column}/operations/threads" for column in numeric_base)
    if numeric.get("cycles") and numeric.get("instructions"):
        derived.append("instructions/cycles")
    return derived


def derived_metrics(df):
    key = _metric_cache_key(df)
    if key is not None:
        return list(_derived_metrics_cached(key))
    return _derived_metrics_uncached(df)


derived_metrics.cache_clear = _derived_metrics_cached.cache_clear
derived_metrics.cache_info = _derived_metrics_cached.cache_info


def strip_run_id(name):
    head, _, tail = str(name).rpartition("-")
    if head and len(tail) == 8:
        try:
            int(tail, 16)
        except ValueError:
            return str(name)
        return head
    return str(name)


def apply_filter(df, filter):
    if not filter:
        return df
    try:
        return query(df, filter)
    except Exception as ex:
        raise SystemExit(f"invalid --filter {filter!r}: {ex}") from ex


def apply_sort(df, sort_by):
    if not sort_by:
        return df
    sort_by = expand_aliases(sort_by)
    if isinstance(sort_by, (list, tuple)):
        tokens = []
        for item in sort_by:
            tokens.extend(_cfg._split_commas(str(item)))
    else:
        tokens = _cfg._split_commas(str(sort_by))
    keys, ascending, temp_columns = [], [], []
    for token in tokens:
        token = token.strip()
        if not token:
            continue
        desc = False
        if token.startswith("-"):
            desc = True
            token = token[1:].strip()
        elif token.startswith("+"):
            token = token[1:].strip()
        elif token.lower().endswith(":desc"):
            desc = True
            token = token[:-5].strip()
        elif token.lower().endswith(":asc"):
            token = token[:-4].strip()
        if not token:
            continue
        if token not in df.columns and _expression_like(token):
            try:
                with contextlib.redirect_stderr(io.StringIO()):
                    df, evaluated = eval_events(df, [token])
            except (Exception, SystemExit):
                evaluated = []
            if token in evaluated:
                temp_columns.append(token)
        if token not in df.columns:
            raise SystemExit(
                f"sort-by column not found: {token!r}; available: "
                f"{', '.join(str(c) for c in df.columns)}"
            )
        keys.append(token)
        ascending.append(not desc)
    if not keys:
        return df
    try:
        out = df.sort_values(
            by=keys,
            ascending=ascending,
            kind="stable",
            na_position="last",
            ignore_index=True,
        )
    except Exception:
        work = df.copy()
        for key in keys:
            try:
                work[key] = work[key].astype(str)
            except Exception:
                pass
        try:
            out = work.sort_values(
                by=keys,
                ascending=ascending,
                kind="stable",
                na_position="last",
                ignore_index=True,
            )
        except Exception as ex:
            raise SystemExit(f"cannot sort by {', '.join(keys)}: {ex}") from ex
    if temp_columns:
        try:
            out = out.drop(columns=[c for c in temp_columns if c in out.columns])
        except Exception:
            pass
    try:
        out.attrs.update(getattr(df, "attrs", {}) or {})
    except Exception:
        pass
    return out


def merge_envelope_data(payload, df):
    for key in (*_IDENTITY_COLUMNS, "time"):
        if key in payload and key not in df.columns:
            df[key] = payload[key]
    for key in ("data", "config", "info", "id"):
        if payload.get(key) is not None and key not in df.attrs:
            df.attrs[key] = payload[key]
    analyze = payload.get("analyze")
    if isinstance(analyze, dict):
        df.attrs["analyze"] = True
        columns = analyze.get("columns")
        if isinstance(columns, list):
            df.attrs["analyze_columns"] = list(columns)
        for key, attr in (
            ("file", "analyze_file"),
            ("name", "analyze_name"),
        ):
            if key in analyze:
                df.attrs.setdefault(attr, analyze[key])
    return _order_bench_columns(df)


def eval_events(df, events):
    if any(n in (df.index.names or []) for n in _IDENTITY_COLUMNS):
        df = df.reset_index()
    if events is None:
        events = []
    else:
        events = expand_names(
            df,
            expand_auto(df, _split_list(expand_aliases(events), expand=False)),
            pool=metric_columns(df) + data_columns(df),
        )
    events = _split_list(events) or (metric_columns(df) + derived_metrics(df))
    if not events:
        raise SystemExit("no metric columns found in data")
    out, created, counter = [], [], [0]
    copied = False
    for event in events:
        if event in df.columns:
            out.append(event)
            continue
        if not copied:
            df = df.copy()
            copied = True
        try:
            rewritten, temps = _inject_baselines(df, event, counter)
            created.extend(temps)
            rewritten = quote_columns(df, rewritten)
        except ValueError as ex:
            print(
                f"Warning: failed to evaluate expression {event!r}: {ex}",
                file=sys.stderr,
            )
            continue
        try:
            df[event] = df.eval(rewritten, engine="python")
            out.append(event)
        except Exception as ex:
            print(
                f"Warning: failed to evaluate expression {event!r}: {ex}",
                file=sys.stderr,
            )
    for name in created:
        if name in df.columns:
            del df[name]
    if not out:
        raise SystemExit("no metric columns found in data")
    return df, out


def generic_frame(payload):
    return json_frame(payload)


def stdin_is_pipe():
    try:
        if sys.stdin.isatty():
            return False
        mode = os.fstat(sys.stdin.fileno()).st_mode
    except Exception:
        return True
    return stat.S_ISFIFO(mode) or stat.S_ISREG(mode)


def load(args, stdin=True, numeric=False, parse_fn=None):
    parse_fn = parse_fn or parse
    if stdin and not sys.stdin.isatty():
        try:
            raw = sys.stdin.read()
        except Exception:
            raw = ""
        if not (raw and raw.strip()) and stdin_is_pipe() and not args.data:
            raise SystemExit(
                "no data received on stdin; the producer failed or produced no output"
            )
        if raw and raw.strip():
            try:
                payload = loads_json(raw)
            except ValueError as ex:
                try:
                    return table_to_df(raw)
                except Exception as exc:
                    raise SystemExit(
                        f"failed to parse piped data "
                        f"(expected a JSON envelope or a perf result table): {ex}"
                    ) from exc
            if isinstance(payload, dict) and isinstance(payload.get("output"), list):
                return _tag_source(
                    merge_envelope_data(payload, envelope_frame(payload)), None
                )
            frame = json_frame(payload)
            if frame is None or frame.empty:
                raise SystemExit(
                    "piped JSON must be an envelope with 'output' or a table of records"
                )
            if numeric and not _has_numeric(frame):
                raise SystemExit(
                    "piped JSON must be an envelope with 'output' or a table of records"
                )
            return _tag_source(frame, None)
    if not args.data:
        raise SystemExit("no data paths; use '-- data/' or pipe JSON via stdin")
    files = _read_result_paths(args.data)
    if not files:
        raise SystemExit(f"no data files found in {args.data!r}")
    records, envelopes = [], []
    for path, explicit in files:
        try:
            is_record_file = is_record(path)
        except Exception:
            is_record_file = False
        (records if is_record_file else envelopes).append((path, explicit))
    frames = []
    if envelopes:
        loaded = []
        for path, explicit in envelopes:
            frame = _read_envelope_json(path, strict=explicit, numeric=numeric)
            if frame is None:
                print(
                    f"skipping {path}: not a perf envelope or result table",
                    file=sys.stderr,
                )
                continue
            loaded.append(frame)
        if not loaded and not records:
            raise SystemExit(f"no readable data in {args.data!r}")
        if loaded:
            merged = pd.concat(loaded, ignore_index=True)
            _restore_attrs(loaded, merged)
            frames.append(merged)
    if records:
        frames.append(parse_fn([p for p, _ in records]))
    if not frames:
        raise SystemExit(f"no readable data in {args.data!r}")
    out = pd.concat(frames, ignore_index=True)
    _restore_attrs(frames, out)
    return out


def resolve_groupby(df, groupby, default_groupby=None):
    if groupby is not None:
        groupby = expand_aliases(groupby)
    if default_groupby is None:
        default_groupby = _cfg.groupby_default("view")
    rec = _as_records(df)
    return [
        c
        for c in expand_names(
            rec,
            _split_list(groupby if groupby is not None else ",".join(default_groupby)),
            pool=rec.columns,
        )
        if c in rec.columns
    ]


def format_frame(frame):
    if frame is None:
        return ""
    try:
        columns = list(frame.columns)
    except Exception:
        columns = []
    if not columns:
        return ""
    try:
        out = _markdown_frame(format_table(frame))
        return _to_markdown(out)
    except Exception:
        try:
            return frame.to_string(index=False)
        except Exception:
            return str(frame)


def _envelope_columns(row, _cache=None):
    out = {}
    for key, value in dict(row or {}).items():
        if isinstance(value, dict):
            buckets = key == "data"
            cache_key = _nested_key(key, value, buckets) if _cache is not None else None
            flat = _cache.get(cache_key) if cache_key is not None else None
            if flat is None:
                flat = {}
                _flatten_into(key, value, flat, buckets=buckets)
                if cache_key is not None and len(_cache) < 4096:
                    _cache[cache_key] = flat
            out.update(flat)
        else:
            out[key] = value
    return out


@functools.cache
def _system_perf():
    for directory in os.get_exec_path():
        candidate = os.path.join(directory, "perf")
        if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
            return candidate
    for candidate in ("/usr/bin/perf", "/usr/sbin/perf"):
        if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
            return candidate
    return None


def _table_number(value, duration=False):
    if isinstance(value, str) and value.strip().lower() in _TABLE_EMPTY:
        return float("nan")
    if isinstance(value, str):
        text = value.strip()
        if text.endswith("%"):
            try:
                return float(text[:-1].strip())
            except ValueError:
                return value
    if duration:
        match = _DURATION_RE.match(str(value).strip())
        if match:
            return float(match.group(1)) * _DURATION_SCALE[match.group(3)]
    try:
        return float(value)
    except (TypeError, ValueError):
        return value


def _token_spans(text):
    spans, start = [], None
    for i, char in enumerate(text):
        if char.isspace():
            if start is not None:
                spans.append((start, i))
                start = None
        elif start is None:
            start = i
    if start is not None:
        spans.append((start, len(text)))
    return spans


def _format_duration_ns(ns):
    if ns < 0:
        return f"{ns:.2f}"
    if ns < 1e3:
        return f"{ns:.2f}ns"
    if ns < 1e6:
        return f"{ns / 1e3:.2f}us"
    if ns < 1e9:
        return f"{ns / 1e6:.2f}ms"
    return f"{ns / 1e9:.2f}s"


def _format_char(value):
    if isinstance(value, str):
        return value
    if isinstance(value, (list, tuple, set)):
        return "".join(_format_char(item) for item in value)
    try:
        if _blank(value):
            return ""
    except Exception:
        pass
    try:
        number = int(value)
    except (TypeError, ValueError):
        try:
            number = int(float(value))
        except (TypeError, ValueError):
            return "" if _blank(value) else str(value)
    if number == 0:
        return "\\0"
    if 32 < number < 127:
        return chr(number)
    if number == 32:
        return "\\x20"
    if 0 <= number <= 0xFF:
        return f"\\x{number:02x}"
    if number > 0:
        width = max(1, (number.bit_length() + 7) // 8)
        raw = number.to_bytes(width, "little").rstrip(b"\0")
        if raw:
            return "".join(_format_char(byte) for byte in raw)
    return format_number(value)


def _data_char_addrs(df):
    addrs = set()
    attrs = getattr(df, "attrs", {}) or {}
    values = list(attrs.get("data_chars") or ())
    data = attrs.get("data")
    if isinstance(data, dict):
        values.extend(data.get("chars") or ())
    for value in values:
        try:
            addrs.add(int(value))
        except (TypeError, ValueError):
            continue
    return addrs


def _data_column_addr(column):
    text = str(column)
    if not text.startswith("data."):
        return None
    try:
        return int(text[len("data.") :], 0)
    except (TypeError, ValueError):
        return None


def _is_plain_series(series):
    try:
        if _is_bool_series(series):
            return True
        if pd.api.types.is_integer_dtype(series):
            return True
        return not pd.api.types.is_numeric_dtype(series)
    except Exception:
        return False


def _is_metric_series(series):
    try:
        return bool(pd.api.types.is_float_dtype(series))
    except Exception:
        return False


def _is_numeric(df, column):
    try:
        if pd.api.types.is_bool_dtype(df[column]):
            return False
        return bool(pd.api.types.is_numeric_dtype(df[column]))
    except Exception:
        return False


def _expression_like(name):
    return isinstance(name, str) and any(ch in name for ch in "()+-*/%")


def _restore_attrs(frames, df):
    for frame in frames:
        for key in (
            "data",
            "config",
            "info",
            "id",
            "analyze",
            "analyze_columns",
            "analyze_file",
            "analyze_name",
        ):
            value = (getattr(frame, "attrs", {}) or {}).get(key)
            if value is not None and key not in df.attrs:
                try:
                    df.attrs[key] = value
                except Exception:
                    pass


def _nested_key(prefix, node, buckets):
    try:
        return (
            prefix,
            bool(buckets),
            orjson.dumps(
                node,
                option=orjson.OPT_SORT_KEYS | orjson.OPT_NON_STR_KEYS,
            ),
        )
    except Exception:  # pragma: no cover
        return None


def _json_tables(node, out):
    if isinstance(node, dict):
        for value in node.values():
            _json_tables(value, out)
    elif isinstance(node, list):
        if node and all(isinstance(item, dict) for item in node):
            out.append(node)
            return
        for value in node:
            _json_tables(value, out)


def _json_split_frame(payload):
    data = payload.get("data")
    if not isinstance(data, list):
        return None
    columns = payload.get("columns")
    if isinstance(columns, list):
        index = payload.get("index")
        try:
            return pd.DataFrame(
                data, columns=columns, index=index if isinstance(index, list) else None
            )
        except Exception:
            return pd.DataFrame()
    schema = payload.get("schema")
    if isinstance(schema, dict):
        fields = schema.get("fields")
        if isinstance(fields, list):
            names = [
                field.get("name")
                for field in fields
                if isinstance(field, dict) and field.get("name") is not None
            ]
            if names:
                if not data:
                    return pd.DataFrame(columns=names)
                if all(isinstance(row, dict) for row in data):
                    try:
                        return pd.DataFrame(data)
                    except Exception:
                        return pd.DataFrame()
                if all(isinstance(row, (list, tuple)) for row in data):
                    if all(len(row) == len(names) for row in data):
                        try:
                            return pd.DataFrame(data, columns=names)
                        except Exception:
                            return pd.DataFrame()
                    return pd.DataFrame()
                return pd.DataFrame()
    return None


def _json_dict_frame(payload):
    values = list(payload.values())
    if not values:
        return pd.DataFrame()
    if all(isinstance(value, dict) for value in values):
        try:
            first = values[0]
            if any(len(value) != len(first) for value in values[1:]):
                return None
            keys = frozenset(first)
            if any(frozenset(value) != keys for value in values[1:]):
                return None
            return pd.DataFrame(payload)
        except Exception:
            return None
    if all(isinstance(value, (list, tuple)) for value in values):
        try:
            return pd.DataFrame(payload)
        except Exception:
            return None
    if all(
        not isinstance(value, (dict, list, tuple, set, frozenset)) for value in values
    ):
        try:
            return pd.DataFrame([payload])
        except Exception:
            return None
    return None


def _flatten_into(prefix, node, out, buckets=False):
    for key, value in (node or {}).items():
        if buckets and key in _DATA_BUCKETS:
            if isinstance(value, dict):
                _flatten_into(prefix, value, out)
            continue
        if isinstance(value, dict):
            _flatten_into(f"{prefix}.{key}", value, out)
        else:
            out[f"{prefix}.{key}"] = value


def _scalar(text):
    if len(text) > 1 and text[0] == text[-1] and text[0] in ("'", '"'):
        return text[1:-1]
    try:
        return int(text, 0)
    except ValueError:
        pass
    try:
        return float(text)
    except ValueError:
        return text


def _members(series, value):
    want = _scalar(value)
    if isinstance(want, (str, int, float, bool)) or want is None:
        try:
            has_containers = bool(
                series.map(
                    lambda v: isinstance(v, (list, tuple, set, frozenset, dict))
                ).any()
            )
        except Exception:
            has_containers = True
        if not has_containers:
            try:
                return series.isin([want])
            except Exception:
                pass
    try:
        return series.map(
            lambda v: (
                want in v
                if isinstance(v, (list, tuple, set, frozenset, dict))
                else v == want
            )
        )
    except Exception:
        return series == want


def _memberships(df, expr):
    local = {}
    colmap = {str(c): c for c in df.columns}

    def _sub(match):
        name = match.group("column").strip("`")
        column = colmap.get(name)
        if column is None:
            return match.group(0)
        key = f"_perf_in_{len(local)}"
        local[key] = _members(df[column], match.group("value"))
        return f"@{key}"

    out = []
    for text in _STRING_RE.split(str(expr)):
        if not text or text[0] not in "'\"":
            text = _MEMBERSHIP_RE.sub(_sub, text)
        out.append(text)
    return "".join(out), local


@functools.cache
def _norm_event(name):
    parts = name.split("/")
    base = parts[-2] if len(parts) >= 3 else name
    head, sep, tail = base.rpartition(":")
    if sep and tail and len(tail) <= 3 and all(c in "ukhHGpSDIZW" for c in tail):
        return head
    return base


def _fields_regex(fields):
    fields = list(dict.fromkeys(str(name) for name in fields))
    parts = []
    for name in fields:
        pattern = _FIELD_PATTERNS.get(name)
        if pattern is None:
            pattern = rf"(?P<{name}>\S+)"
        parts.append(pattern)
    tail = r"\s*$"
    last = fields[-1] if fields else ""
    if last == "sym":
        parts[-1] = r"(?P<sym>.*)"
    elif last == "dso":
        parts[-1] = r"(?P<dso>.*)"
    elif last == "comm":
        parts[-1] = r"(?P<comm>.+)"
    elif last in ("event", "time"):
        parts[-1] = rf"(?P<{last}>\S+)"
    else:
        tail = r"\s*(?:.*)$"
    return re.compile(r"^\s*" + r"\s+".join(parts) + tail)


def _parse_lines(text, fields=None):
    if fields is None:
        fields = _FIELDS
    if isinstance(fields, (list, tuple)):
        field_names = [str(part).strip() for part in fields if str(part).strip()]
    else:
        field_names = [part.strip() for part in str(fields).split(",") if part.strip()]
    field_names = list(dict.fromkeys(field_names))
    if field_names == _FIELDS.split(","):
        rows = []
        for line in text.splitlines():
            if not line or line[0] == "#":
                continue
            match = _SAMPLE_RE.match(line)
            if match is None:
                continue
            try:
                pid = int(match.group("pid"))
                period = int(match.group("period"))
                ip = int(match.group("ip"), 16)
            except ValueError:
                continue
            time = match.group("time")
            event = _norm_event(match.group("event"))
            tail = match.group("tail").split()
            if tail and tail[-1].startswith("(") and tail[-1].endswith(")"):
                dso = tail[-1][1:-1]
                sym = " ".join(tail[:-1])
            else:
                dso = ""
                sym = " ".join(tail)
            rows.append(
                {
                    "comm": match.group("comm"),
                    "pid": pid,
                    "time": time,
                    "period": period,
                    "event": event,
                    "ip": ip,
                    "sym": sym or "[unknown]",
                    "dso": dso,
                }
            )
        return pd.DataFrame(rows, columns=list(_FIELDS.split(",")))
    pattern = _fields_regex(field_names)
    rows = []
    for line in text.splitlines():
        if not line or line[0] == "#":
            continue
        match = pattern.match(line)
        if match is None:
            continue
        row = {}
        for name, value in match.groupdict().items():
            value = value.strip()
            if name in ("time", "event") and value.endswith(":"):
                value = value[:-1]
            if name == "event":
                value = _norm_event(value)
            elif name in ("pid", "tid", "cpu", "period"):
                try:
                    value = int(value, 0)
                except (TypeError, ValueError):
                    pass
            elif name == "ip":
                try:
                    value = int(value, 16)
                except (TypeError, ValueError):
                    pass
            elif name == "dso" and value.startswith("(") and value.endswith(")"):
                value = value[1:-1]
            row[name] = value
        rows.append(row)
    return pd.DataFrame(rows, columns=field_names)


def _markdown_escape(text):
    return str(text).translate(_MARKDOWN_ESCAPES)


def _markdown_unescape(text):
    if "\\" not in text:
        return text
    out = []
    escaped = False
    for char in text:
        if escaped:
            if char in _MARKDOWN_PUNCTUATION:
                out.append(char)
            else:
                out.append("\\")
                out.append(char)
            escaped = False
        elif char == "\\":
            escaped = True
        else:
            out.append(char)
    if escaped:
        out.append("\\")
    return "".join(out)


def _markdown_raw_cells_text(text):
    if text.startswith("|"):
        text = text[1:]
    if text.endswith("|"):
        text = text[:-1]
    if "\\" not in text:
        return text.split("|")
    cells = []
    start = 0
    escaped = False
    for index, char in enumerate(text):
        if escaped:
            escaped = False
        elif char == "\\":
            escaped = True
        elif char == "|":
            cells.append(text[start:index])
            start = index + 1
    cells.append(text[start:])
    return cells


def _markdown_raw_cells(line):
    return _markdown_raw_cells_text(str(line).strip())


def _is_markdown_separator(cells):
    if not cells:
        return False
    for cell in cells:
        text = cell.strip()
        if text.startswith(":"):
            text = text[1:]
        if text.endswith(":"):
            text = text[:-1]
        if not text or text.strip("-"):
            return False
    return True


def _markdown_alignment(cell):
    text = cell.strip()
    if text.startswith(":"):
        return "center" if text.endswith(":") else "left"
    if text.endswith(":"):
        return "right"
    return "center"


def _markdown_cell_value(cell, alignment, width):
    if len(cell) != width or width < 2:
        return cell.strip()
    inner = cell[1:-1]
    if alignment == "left":
        return inner.rstrip()
    if alignment == "right":
        return inner.lstrip()
    return inner.strip()


def _read_markdown(lines):
    rows = []
    for line in lines:
        text = line.strip()
        if text.startswith("|"):
            rows.append(_markdown_raw_cells_text(text))
    if len(rows) < 2:
        raise ValueError("unrecognized perf result table")
    separator_index = next(
        (index for index, row in enumerate(rows) if _is_markdown_separator(row)),
        None,
    )
    header = rows[0]
    data_rows = [
        row for index, row in enumerate(rows[1:], 1) if index != separator_index
    ]
    if not data_rows:
        raise ValueError("unrecognized perf result table")
    separator = rows[separator_index] if separator_index is not None else None
    widths = [len(cell) for cell in separator] if separator else []
    alignments = [_markdown_alignment(cell) for cell in separator] if separator else []
    aligned = bool(separator) and len(separator) == len(header)
    if aligned:
        expected = tuple(widths)
        for row in data_rows:
            if len(row) != len(widths) or tuple(map(len, row)) != expected:
                aligned = False
                break
    if aligned:
        columns = [
            _markdown_unescape(_markdown_cell_value(cell, alignment, width))
            for cell, alignment, width in zip(header, alignments, widths)
        ]
        has_escape = any("\\" in line for line in lines)
        data_cols = []
        for cells, alignment, width in zip(zip(*data_rows), alignments, widths):
            if width < 2:
                values = [cell.strip() for cell in cells]
            elif alignment == "left":
                values = [
                    cell[1:-1].rstrip() if len(cell) == width else cell.strip()
                    for cell in cells
                ]
            elif alignment == "right":
                values = [
                    cell[1:-1].lstrip() if len(cell) == width else cell.strip()
                    for cell in cells
                ]
            else:
                values = [
                    cell[1:-1].strip() if len(cell) == width else cell.strip()
                    for cell in cells
                ]
            if has_escape:
                values = [_markdown_unescape(value) for value in values]
            data_cols.append(values)
        frame = pd.DataFrame(dict(enumerate(data_cols)))
        frame.columns = columns
        converted = _convert_columns(frame)
    else:
        columns = [_markdown_unescape(cell.strip()) for cell in header]
        data = [[_markdown_unescape(cell.strip()) for cell in row] for row in data_rows]
        width = len(columns)
        data = [(row + [""] * width)[:width] for row in data]
        converted = _convert_columns(pd.DataFrame(data, columns=columns))
    if columns and columns[0] == "":
        index = converted.iloc[:, 0]
        converted = converted.iloc[:, 1:]
        try:
            if index.dtype.kind == "f" and (index % 1 == 0).all():
                index = index.astype("int64")
        except Exception:
            pass
        converted.index = pd.Index(index.tolist())
    return converted


def _read_delimited(lines, header):
    sep = "\t" if "\t" in header else ","
    raw = io.StringIO("\n".join(lines))
    lines.clear()
    try:
        df = pd.read_csv(raw, sep=sep, engine="c")
    except Exception:
        raw = io.StringIO(raw.getvalue())
        try:
            df = pd.read_csv(raw, sep=sep, engine="python")
        except Exception as ex:
            raise ValueError(f"unrecognized perf result table ({ex})") from ex
    return _convert_columns(df)


def _read_fixed(lines, header):
    tokens = _token_spans(header)
    if not tokens:
        return pd.DataFrame()
    right = _right_spans(tokens)
    left = _left_spans(tokens)
    right_cols = [header[start:end].strip() for start, end in right]
    left_cols = [header[start:end].strip() for start, end in left]
    if any(not column for column in right_cols):
        right = None
    if any(not column for column in left_cols):
        left = None
    if right is None and left is None:
        raise ValueError("unrecognized perf result table")
    data = lines[1:]
    if not data:
        raise ValueError("unrecognized perf result table")
    sample = None
    if left is None:
        spans, columns = right, right_cols
    elif right is None:
        spans, columns = left, left_cols
    else:
        sample_lines = data
        right_rows = [_spans_row(line, right) for line in sample_lines]
        left_rows = [_spans_row(line, left) for line in sample_lines]
        right_dropped = _layout_dropped(sample_lines, right)
        left_dropped = _layout_dropped(sample_lines, left)
        right_score = _layout_score(right_rows) - right_dropped
        left_score = _layout_score(left_rows) - left_dropped
        right_align = _layout_alignment(sample_lines, right, left=False)
        left_align = _layout_alignment(sample_lines, left, left=True)
        if (left_score, -left_dropped, left_align) >= (
            right_score,
            -right_dropped,
            right_align,
        ):
            spans, columns, sample = left, left_cols, left_rows
        else:
            spans, columns, sample = right, right_cols, right_rows
    if sample is None:
        sample = [_spans_row(line, spans) for line in data]
    durations = [is_duration_col(column) for column in columns]
    kinds = [
        _classify((row[index] for row in sample), durations[index])
        for index in range(len(columns))
    ]
    dedupe = [
        kind == "text" and _repeated(row[index] for row in sample)
        for index, kind in enumerate(kinds)
    ]
    cells = _parse_fixed(data, spans, kinds, durations, dedupe)
    del data
    lines.clear()
    return pd.DataFrame(dict(zip(columns, cells)))


def _right_spans(tokens):
    ends = [end for _, end in tokens]
    starts = [0] + [ends[i - 1] + 1 for i in range(1, len(ends))]
    spans = list(zip(starts, ends))
    spans[-1] = (spans[-1][0], None)
    return spans


def _left_spans(tokens):
    starts = [0] + [start for start, _ in tokens[1:]]
    return list(zip(starts, [*starts[1:], None]))


def _spans_row(line, spans):
    length = len(line)
    return [
        (line[start:end] if end is not None else line[start:]).strip()
        if start < length
        else ""
        for start, end in spans
    ]


def _layout_score(rows):
    score = 0
    for row in rows:
        for value in row:
            if not value:
                continue
            try:
                float(value[:-1] if value.endswith("%") else value)
                score += 1
                continue
            except ValueError:
                pass
            if _DURATION_SCORE_RE.fullmatch(value):
                score += 1
    return score


def _layout_dropped(lines, spans):
    dropped = 0
    for line in lines:
        for (_, end), (start, _) in zip(spans, spans[1:]):
            if end is not None and start > end:
                dropped += sum(1 for char in line[end:start] if not char.isspace())
    return dropped


def _layout_alignment(lines, spans, left):
    hits = 0
    for line in lines:
        for start, end in spans:
            if start >= len(line):
                continue
            cell = line[start:end]
            if not cell.strip():
                continue
            if not (cell[0] if left else cell[-1]).isspace():
                hits += 1
    return hits


def _repeated(values):
    seen = [value for value in values if value]
    return len(seen) > 1 and len(set(seen)) <= len(seen) // 2


def _parse_fixed(data, spans, kinds, durations, dedupe):
    cells = [[] for _ in kinds]
    append = [cell.append for cell in cells]
    cache = [{} if dedupe[index] else None for index in range(len(kinds))]
    nan = float("nan")
    for line in data:
        length = len(line)
        for index, (start, end) in enumerate(spans):
            if start >= length:
                value = ""
            elif end is None:
                value = line[start:].strip()
            else:
                value = line[start:end].strip()
            kind = kinds[index]
            if value:
                if kind == "num":
                    number = _table_number(value)
                    if isinstance(number, float):
                        append[index](number)
                        continue
                elif kind == "dur":
                    match = _DURATION_RE.match(value)
                    if match:
                        append[index](
                            float(match.group(1)) * _DURATION_SCALE[match.group(3)]
                        )
                        continue
                    try:
                        append[index](float(value))
                        continue
                    except ValueError:
                        pass
                elif kind == "mixed":
                    append[index](_table_number(value, durations[index]))
                    continue
                if value.lower() in _TABLE_EMPTY:
                    append[index](nan)
                else:
                    bucket = cache[index]
                    if bucket is not None:
                        value = bucket.setdefault(value, value)
                    append[index](value)
            else:
                append[index](nan)
    return cells


def _convert_columns(df):
    for column in list(df.columns):
        series = df[column]
        duration = is_duration_col(column)
        try:
            unique = list(dict.fromkeys(series.tolist()))
            if unique and all(isinstance(value, str) for value in unique):
                trimmed_map = {value: value.strip() for value in unique}
                kind = _classify(unique, duration)
                if kind == "blank":
                    df[column] = _convert_column(series, duration, kind)
                    continue
                blank_values = set()
                for value in unique:
                    if trimmed_map[value].lower() in _TABLE_EMPTY:
                        blank_values.add(value)
                has_blank = bool(blank_values)
                if kind == "text":
                    if not has_blank:
                        df[column] = series.astype(object)
                        continue
                    df[column] = _convert_column(
                        series,
                        duration,
                        kind,
                        blank=series.isin(blank_values),
                    )
                    continue
                trimmed = series.map(trimmed_map)
                blank = (
                    series.isin(blank_values)
                    if has_blank
                    else pd.Series(False, index=series.index)
                )
                df[column] = _convert_column(
                    series, duration, kind, trimmed=trimmed, blank=blank
                )
                continue
        except (TypeError, ValueError):
            pass
        trimmed = _trimmed(series)
        blank = _blank_mask(series, trimmed)
        kind = _classify(series, duration)
        df[column] = _convert_column(
            series, duration, kind, trimmed=trimmed, blank=blank
        )
    return df


def _classify(series, duration):
    kind = None
    for value in _sample_values(series):
        if value is None:
            continue
        if isinstance(value, str):
            value = value.strip()
            if value.lower() in _TABLE_EMPTY:
                continue
        else:
            try:
                if bool(pd.isna(value)):
                    continue
            except (TypeError, ValueError):
                pass
        try:
            text = value if isinstance(value, str) else str(value).strip()
            if isinstance(value, str) and text.endswith("%"):
                float(text[:-1].strip())
            else:
                float(value)
            current = "num"
        except (TypeError, ValueError):
            if duration and _DURATION_RE.match(
                value if isinstance(value, str) else str(value).strip()
            ):
                current = "dur"
            else:
                current = "text"
        if kind is None:
            kind = current
        elif kind != current:
            if {kind, current} <= {"num", "dur"}:
                kind = "dur"
            else:
                return "mixed"
    return kind or "blank"


def _sample_values(series):
    tolist = getattr(series, "tolist", None)
    if callable(tolist):
        return tolist()
    return list(series)


def _is_empty(value):
    if value is None:
        return True
    if isinstance(value, str):
        return value.strip().lower() in _TABLE_EMPTY
    try:
        return bool(pd.isna(value))
    except (TypeError, ValueError):
        return False


def _convert_column(series, duration, kind, trimmed=None, blank=None):
    if kind == "blank":
        return pd.Series(float("nan"), index=series.index, dtype=float)
    if kind == "text":
        if blank is None:
            blank = _blank_mask(series)
        values = series.astype(object)
        if bool(blank.any()):
            values = values.mask(blank, float("nan"))
        return values
    if trimmed is None:
        trimmed = _trimmed(series)
    if blank is None:
        blank = _blank_mask(series, trimmed)
    if kind == "num":
        numbers = pd.to_numeric(trimmed, errors="coerce")
        if bool((numbers.notna() | blank).all()):
            return numbers.astype(float)
        parsed = pd.Series(
            [_table_number(value, False) for value in series.tolist()],
            index=series.index,
        )
        numbers = pd.to_numeric(parsed, errors="coerce")
        if bool((numbers.notna() | blank).all()):
            return numbers.astype(float)
    elif kind == "dur":
        try:
            parts = trimmed.str.extract(_DURATION_RE)
            numbers = pd.to_numeric(parts[0], errors="coerce")
            values = numbers * parts[2].map(_DURATION_SCALE)
        except (AttributeError, KeyError, TypeError, ValueError):
            values = None
        if values is not None and bool((values.notna() | blank).all()):
            return values.astype(float)
        return _convert_values(series, duration=True)
    if duration:
        return _convert_values(series, duration=True)
    return _convert_mixed(series, trimmed, blank)


def _convert_values(series, duration):
    return pd.Series(
        [_table_number(value, duration) for value in series.tolist()],
        index=series.index,
    )


def _convert_mixed(series, trimmed, blank):
    numbers = pd.to_numeric(trimmed, errors="coerce")
    values = numbers.astype(float).astype(object)
    bad = (~numbers.notna()) & (~blank)
    if bool(bad.any()):
        values[bad] = series.astype(object)[bad]
    if bool(blank.any()):
        values[blank] = float("nan")
    return values


def _blank_mask(series, trimmed=None):
    try:
        text = _trimmed(series) if trimmed is None else trimmed
        mask = text.str.lower().isin(_TABLE_EMPTY)
    except (AttributeError, TypeError):
        mask = series.map(_is_empty)
    try:
        return mask | series.isna()
    except TypeError:
        return mask


def _trimmed(series):
    try:
        return series.str.strip()
    except (AttributeError, TypeError):
        return series


def _blank(value):
    try:
        return bool(pd.isna(value))
    except (TypeError, ValueError):
        return False


def _format_duration_values(series):
    try:
        vals = pd.to_numeric(series, errors="coerce").to_numpy(dtype=float, copy=False)
    except Exception:
        return [format_duration(v) for v in series]
    out = []
    append = out.append
    raw = list(series) if not isinstance(series, list) else series
    for x, original in zip(vals, raw):
        if math.isnan(x):
            append(format_duration(original))
        else:
            append(_format_duration_ns(x))
    return out


def _format_number_values(series):
    try:
        vals = pd.to_numeric(series, errors="coerce").to_numpy(dtype=float, copy=False)
    except Exception:
        return [format_number(v) for v in series]
    out = []
    append = out.append
    raw = list(series) if not isinstance(series, list) else series
    for x, original in zip(vals, raw):
        if math.isnan(x):
            append(format_number(original))
        else:
            append(f"{x:.2f}")
    return out


def _is_bool_series(s):
    try:
        if pd.api.types.is_bool_dtype(s):
            return True
    except Exception:
        pass
    try:
        if getattr(s, "dtype", None) is not None and str(
            getattr(s, "dtype")
        ).startswith("bool"):
            return True
    except Exception:
        pass
    return False


def _json_records(df):
    try:
        records = df.to_dict(orient="records")
    except Exception:
        records = []
    try:
        for row in records:
            for key, value in list(row.items()):
                try:
                    if pd.isna(value):
                        row[key] = None
                except (TypeError, ValueError):
                    continue
    except Exception:
        pass
    return records


def _cell_text(value):
    kind = type(value)
    if kind is str:
        return value if "\n" not in value and "\r" not in value else one_line(value)
    if value is None:
        return ""
    if kind is float:
        return "" if math.isnan(value) else str(value)
    if kind is int or kind is bool:
        return str(value)
    try:
        if pd.isna(value):
            return ""
    except (TypeError, ValueError):
        pass
    return str(value)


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


def _markdown_frame(frame):
    out = frame.copy()
    for column in out.columns:
        try:
            out[column] = [_markdown_escape(_cell_text(value)) for value in out[column]]
        except Exception:
            pass
    try:
        out = out.astype(object).where(pd.notna(out), "")
    except Exception:
        pass
    return out


def _to_markdown(frame):
    return frame.to_markdown(
        index=True,
        disable_numparse=False,
        preserve_whitespace=True,
        floatfmt=".3f",
    )


def _write_frame(frame):
    if frame is None:
        return
    try:
        if not list(frame.columns):
            print(frame.to_string(index=False), flush=True)
            return
        out = _markdown_frame(frame)
        print(_to_markdown(out), flush=True)
    except Exception:
        try:
            print(frame.to_string(index=False), flush=True)
        except Exception:
            print(str(frame), flush=True)


@functools.cache
def _match(pattern, text):
    return (
        re.fullmatch(
            "".join(
                ".*" if c == "*" else "." if c == "?" else re.escape(c)
                for c in str(pattern)
            ),
            str(text),
        )
        is not None
    )


def _metric_cache_key(df):
    try:
        columns = tuple(df.columns)
        dtypes = tuple(df[c].dtype for c in columns)
        try:
            names = df.index.names or ()
        except Exception:
            names = ()
        index_names = tuple(str(name) for name in names if name is not None)
        key = (columns, dtypes, index_names)
        hash(key)
        return key
    except Exception:
        return None


def _tag_source(df, path):
    try:
        df[_SOURCE_COL] = Path(path).name if path is not None else "<stdin>"
    except Exception:
        pass
    return df


def _find_baseline_rows(df, key):
    for column in ("file", "name"):
        if column in df.columns:
            try:
                hit = df[column].astype(str) == key
            except Exception:
                continue
            if bool(hit.any()):
                return df[hit]
    return None


def _baseline_values(df, key, metric):
    base = _find_baseline_rows(df, key)
    if base is None:
        raise ValueError(f"baseline group {key!r} not found in 'file'/'name'")
    if metric not in df.columns:
        raise ValueError(f"baseline metric {metric!r} not found in data")
    try:
        return float(base[metric].mean())
    except (TypeError, ValueError) as ex:
        raise ValueError(f"baseline metric {metric!r} is not numeric") from ex


def _inject_baselines(df, expression, counter):
    temps = []

    def _sub(match):
        metric = match.group("metric")
        values = _baseline_values(df, match.group("key"), metric)
        safe = (
            "".join(c if c.isalnum() or c == "_" else "_" for c in metric) or "metric"
        )
        name = f"{_BASELINE_TMP}_{safe}_{counter[0]}"
        counter[0] += 1
        while name in df.columns:
            name = f"{name}_"
        df[name] = values
        temps.append(name)
        return name

    try:
        return _BASELINE_RE.sub(_sub, expression), temps
    except ValueError:
        for name in temps:
            if name in df.columns:
                del df[name]
        raise


def _has_numeric(df):
    try:
        for column in df.columns:
            try:
                if pd.api.types.is_numeric_dtype(df[column]):
                    return True
            except Exception:
                continue
    except Exception:
        return False
    return False


def _read_table_text(text, path, strict=True):
    if str(text).lstrip()[:1] in ("{", "["):
        if not strict:
            return None
        raise SystemExit(
            f"invalid envelope JSON in {path!r}: missing 'output' "
            "(expected a perf envelope or a result table)"
        )
    try:
        df = table_to_df(text)
    except ValueError as ex:
        if not strict:
            return None
        raise SystemExit(f"cannot read {path!r} as a perf result table: {ex}") from ex
    if df is None or df.empty:
        if not strict:
            return None
        raise SystemExit(f"no data rows in {path!r}")
    return _tag_source(df, path)


def _read_envelope_json(path, strict=True, numeric=False):
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            text = fh.read()
    except OSError as ex:
        if not strict:
            return None
        raise SystemExit(f"cannot read {path!r}: {ex}") from ex
    try:
        payload = loads_json(text)
    except ValueError:
        return _read_table_text(text, path, strict)
    if isinstance(payload, dict) and isinstance(payload.get("output"), list):
        return _tag_source(merge_envelope_data(payload, envelope_frame(payload)), path)
    if str(text).lstrip()[:1] in ("{", "["):
        try:
            frame = json_frame(payload)
        except Exception:
            frame = None
        if (
            frame is not None
            and not frame.empty
            and (not numeric or _has_numeric(frame))
        ):
            return _tag_source(frame, path)
    return _read_table_text(text, path, strict)


def _read_result_paths(paths):
    data = []
    for p in map(Path, paths):
        if p.is_file():
            data.append((p, True))
            continue
        if p.is_dir():
            for f in p.rglob("*"):
                try:
                    if not f.is_file():
                        continue
                except OSError:
                    continue
                name = f.name
                if (
                    name.endswith(".json")
                    or name.startswith("perf.data")
                    or name.endswith(".data")
                    or f.suffix.lower() in _TABLE_EXTS
                ):
                    data.append((f, False))
            continue
        if p.exists():
            raise SystemExit(f"data path {str(p)!r} is not a file or directory")
        raise SystemExit(f"data path {str(p)!r} does not exist")
    return data


def _list_patterns(target):
    pats = []
    stack = [target] if target is not None else []
    while stack:
        entry = stack.pop(0)
        if entry is None:
            continue
        if isinstance(entry, (list, tuple)):
            stack[:0] = list(entry)
            continue
        text = str(entry).strip()
        if text:
            pats.append(text)
    return pats


def _filter_list_df(df, pats):
    if not pats or df is None or "name" not in df.columns:
        return df
    try:
        names = df["name"].astype(str)
    except Exception:
        return df
    mask = None
    try:
        for pat in pats:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", UserWarning)
                hit = names.str.contains(pat, regex=True, na=False)
            mask = hit if mask is None else mask | hit
    except re.error as ex:
        raise SystemExit(f"invalid --list pattern {pat!r}: {ex}") from ex
    except Exception:
        mask = None
    if mask is None:
        keep = []
        for name in names.tolist():
            hit = False
            for pat in pats:
                try:
                    if re.search(pat, name):
                        hit = True
                        break
                except re.error as ex:
                    raise SystemExit(f"invalid --list pattern {pat!r}: {ex}") from ex
            keep.append(hit)
        try:
            return df[keep].reset_index(drop=True)
        except Exception:
            return df
    try:
        return df[mask.to_numpy(dtype=bool, na_value=False)].reset_index(drop=True)
    except Exception:
        return df


def _resolve_list_columns(df, events, strict=True):
    spec = expand_names(df, _split_list(events, expand=False))
    unknown = [c for c in spec if c not in df.columns]
    if unknown:
        if strict:
            raise SystemExit(
                f"unknown columns: {', '.join(unknown)}; "
                f"available: {', '.join(str(c) for c in df.columns)}"
            )
        spec = [c for c in spec if c in df.columns]
    return df[spec] if spec else df


def _order_bench_columns(df, events=None):
    try:
        cols = list(df.columns)
    except Exception:
        return df
    present = set(cols)
    lead = [c for c in _IDENTITY_COLUMNS if c in present]
    config_cols = sorted(c for c in cols if str(c).startswith("config."))
    data_cols = sorted(c for c in cols if str(c).startswith("data."))
    meta = [c for c in ("operations", "threads") if c in present]
    ordered = lead + config_cols + data_cols + meta
    seen = set(ordered)
    if events:
        try:
            for e in events:
                if e in present and e not in seen:
                    ordered.append(e)
                    seen.add(e)
        except Exception:
            pass
    ordered += [c for c in cols if c not in seen]
    if ordered == cols:
        return df
    try:
        return df[ordered]
    except Exception:
        return df


def _as_records(df):
    index = getattr(df, "index", None)
    names = list(getattr(index, "names", []) or [])
    try:
        if isinstance(df.index, pd.MultiIndex) or any(
            n in names for n in _IDENTITY_COLUMNS
        ):
            out = df.reset_index()
            try:
                out.attrs.update(getattr(df, "attrs", {}) or {})
            except Exception:  # pragma: no cover
                pass
            return out
    except Exception:
        pass
    return df
