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
import contextvars
import copy
import functools
import inspect
import math
import os
import re
import sys

import pandas as pd
from rich.console import Console
from rich.markup import escape
from rich.progress import (
    BarColumn,
    MofNCompleteColumn,
    Progress as _RichProgress,
    SpinnerColumn,
    TaskProgressColumn,
    TextColumn,
    TimeElapsedColumn,
    TimeRemainingColumn,
)

from .core import _split_list

__all__ = [
    "Progress",
    "begin_stage",
    "bench_code",
    "bench_snippet",
    "embed",
    "end_stage",
    "format_table",
    "parse_code",
    "parse_option_value",
    "parse_target_args",
    "parse_value",
    "region",
    "set_label",
    "set_total",
    "split_after_dashes",
    "split_spec",
    "stop_progress",
    "target_text",
    "with_progress",
]


_active_progress = contextvars.ContextVar("perf_progress", default=None)


class Progress:
    def __init__(self, total=None, description="", *, quiet=False):
        self._total = total
        self._dynamic = total is None
        self._done = 0
        self._label = str(description or "")
        self._description = self._label
        try:
            tty = sys.stderr.isatty()
        except Exception:
            tty = False
        self._enabled = not quiet and bool(tty)
        self._bar = None
        self._task = None
        self._token = None

    def __enter__(self):
        try:
            sys.stderr.fileno()
            renderable = self._enabled
        except Exception:
            renderable = False
        self._bar = _RichProgress(
            SpinnerColumn(),
            TextColumn("[progress.description]{task.description}"),
            BarColumn(bar_width=None),
            TaskProgressColumn(),
            MofNCompleteColumn(),
            TimeElapsedColumn(),
            TimeRemainingColumn(),
            console=Console(file=sys.stderr),
            disable=not renderable,
            redirect_stdout=False,
            redirect_stderr=False,
            transient=True,
            auto_refresh=False,
        )
        self._task = self._bar.add_task(escape(self._description), total=self._total)
        self._bar.start()
        self._token = _active_progress.set(self)
        return self

    def __exit__(self, *exc):
        if self._bar is not None:
            self._bar.stop()
            self._bar = None
            self._task = None
        if self._token is not None:
            _active_progress.reset(self._token)
            self._token = None
        return False

    def _refresh(self):
        if self._bar is not None and self._task is not None:
            try:
                self._bar.refresh()
            except Exception:
                pass

    def update(self, description):
        self._description = str(description)
        self._label = self._description
        if self._bar is not None and self._task is not None:
            self._bar.update(self._task, description=escape(self._description))
            self._refresh()

    def set_label(self, label):
        self._label = str(label or "")
        self.update(self._label)

    def set_total(self, total):
        self._dynamic = False
        self._total = total
        self._push_total()

    def _push_total(self):
        if self._bar is not None and self._task is not None:
            self._bar.update(self._task, total=self._total)
            self._refresh()

    def begin(self, stage):
        if stage:
            stage = str(stage)
            self._description = f"{self._label}/{stage}" if self._label else stage
            if self._bar is not None and self._task is not None:
                self._bar.update(self._task, description=escape(self._description))
                self._refresh()
        if self._dynamic and (self._total or 0) < self._done + 1:
            self._total = self._done + 1
            self._push_total()

    def advance(self):
        self._done += 1
        if self._bar is not None and self._task is not None:
            self._bar.advance(self._task)
            self._refresh()

    def end(self):
        self.advance()

    @contextlib.contextmanager
    def stage(self, name):
        self.begin(name)
        try:
            yield
        finally:
            self.advance()


def begin_stage(name):
    progress = _active_progress.get()
    if progress is not None:
        progress.begin(name)


def end_stage():
    progress = _active_progress.get()
    if progress is not None:
        progress.end()


def set_label(label):
    progress = _active_progress.get()
    if progress is not None:
        progress.set_label(label)


def set_total(total):
    progress = _active_progress.get()
    if progress is not None:
        progress.set_total(total)


def stop_progress():
    progress = _active_progress.get()
    if progress is not None:
        progress.__exit__(None, None, None)


def with_progress(total=None, description="", *, quiet=None):
    def decorator(fn):
        @functools.wraps(fn)
        def wrapper(*args, **kwargs):
            if quiet is None:
                bound = _bound_arguments(fn, args, kwargs)
                enabled_quiet = bool(bound.get("quiet", False))
            elif callable(quiet):
                enabled_quiet = bool(quiet(_bound_arguments(fn, args, kwargs)))
            else:
                enabled_quiet = bool(quiet)
            with Progress(total, description, quiet=enabled_quiet):
                return fn(*args, **kwargs)

        return wrapper

    return decorator


def _bound_arguments(fn, args, kwargs):
    try:
        return inspect.signature(fn).bind_partial(*args, **kwargs).arguments
    except Exception:
        return dict(kwargs)


_ASM_NAME_RE = re.compile(r"[.\w$@]+")


_ASM_LABEL = _ASM_NAME_RE


def split_after_dashes(argv):
    if "--" in argv:
        sep = argv.index("--")
        return list(argv[:sep]), list(argv[sep + 1 :])
    return list(argv), []


def _split_top_level(text, *, commas=True, whitespace=False):
    parts, chunk = [], []
    depth = 0
    quote = None
    for char in str(text):
        if quote is not None:
            chunk.append(char)
            if char == quote:
                quote = None
            continue
        if char in "'\"`":
            quote = char
            chunk.append(char)
            continue
        if char in "([{":
            depth += 1
            chunk.append(char)
            continue
        if char in ")]}":
            depth = max(0, depth - 1)
            chunk.append(char)
            continue
        separator = depth == 0 and (
            (commas and char == ",") or (whitespace and char.isspace())
        )
        if separator:
            value = "".join(chunk).strip()
            if value:
                parts.append(value)
            chunk = []
        else:
            chunk.append(char)
    value = "".join(chunk).strip()
    if value:
        parts.append(value)
    return parts


def parse_value(text):
    v = text.strip()
    if v.startswith("module://"):
        return _parse_scalar(v)
    if v.startswith("{") and v.endswith("}"):
        body = v[1:-1].strip()
        if not body:
            return {}
        out = {}
        for item in _split_top_level(body):
            if ":" not in item:
                raise ValueError(f"invalid dict item: {item!r}")
            key, value = item.split(":", 1)
            out[_unquote(key)] = parse_value(value.strip())
        return out
    if v.startswith("[") and v.endswith("]"):
        return [_parse_atom(x) for x in _split_seq(v[1:-1])]
    if "," in v:
        return _split_top_level(v)
    if ":" in v and not v.startswith("["):
        key, value = v.split(":", 1)
        return {key.strip(): parse_value(value.strip())}
    return _parse_scalar(v)


def parse_option_value(value):
    text = str(value).strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in ("'", '"'):
        text = text[1:-1]
    low = text.lower()
    if low in ("true", "yes", "on"):
        return True
    if low in ("false", "no", "off"):
        return False
    try:
        return int(text, 0)
    except ValueError:
        pass
    try:
        number = float(text)
        if math.isfinite(number):
            return number
    except ValueError:
        pass
    return text


def split_spec(value):
    return _split_list(value, expand=False)


def target_text(target):
    if isinstance(target, (list, tuple)):
        return "..".join(str(p) for p in target)
    return "" if target is None else str(target)


def region(target, end=None):
    if end is not None:
        begin = "" if target is None else str(target).strip()
        end = str(end).strip()
        if not begin or not end:
            raise ValueError(f"invalid region {target!r}..{end!r}")
        return (begin, end)
    if isinstance(target, (list, tuple)):
        begin, end = (str(part).strip() for part in target)
        if not begin or not end:
            raise ValueError(f"invalid region {target!r}; expected BEGIN..END")
        return (begin, end)
    text = str(target or "").strip()
    if not text:
        return None
    if ".." not in text:
        return text
    begin, _, end = text.partition("..")
    begin, end = begin.strip(), end.strip()
    if not begin or not end:
        raise ValueError(
            f"invalid symbol or region {target!r}; expected NAME or BEGIN..END"
        )
    return (begin, end)


def bench_code(raw):
    try:
        return parse_code(raw)
    except ValueError as ex:
        raise SystemExit(str(ex)) from ex


def _split_seq(text):
    return _split_top_level(text, commas=True, whitespace=True)


def _unquote(text):
    s = str(text).strip()
    if len(s) >= 2 and s[0] == s[-1] and s[0] in ("'", '"'):
        return s[1:-1]
    return s


def _parse_scalar(text):
    s = _unquote(text)
    if s.lower() == "true":
        return True
    if s.lower() == "false":
        return False
    try:
        return int(s, 0)
    except ValueError:
        pass
    try:
        value = float(s)
        if math.isfinite(value):
            return value
    except ValueError:
        pass
    return s


def _parse_atom(text):
    text = text.strip()
    if text.startswith("{") and text.endswith("}"):
        return parse_value(text)
    if text.startswith("[") and text.endswith("]"):
        return [_parse_atom(y) for y in _split_seq(text[1:-1])]
    if "," in text:
        return [_parse_atom(y) for y in _split_top_level(text) if y.strip()]
    return _parse_scalar(text)


def parse_code(code):
    if code is None:
        return None, None, None
    if isinstance(code, (list, tuple)):
        parts = list(code)
        if not parts:
            return None, None, None
        file = str(parts[0]).strip()
        if len(parts) == 1:
            return (file or None), None, None
        return (file or None), region(parts[1]), None
    text = str(code).strip()
    if not text:
        return None, None, None
    file, sep, rest = text.partition(":")
    if not sep:
        return (text, None, None) if _is_file(text) else (None, None, text)
    prefix = file.strip()
    if not prefix:
        return None, region(rest), None
    if rest[:1].isspace() and not prefix.startswith("~") and not os.path.exists(prefix):
        if _ASM_NAME_RE.fullmatch(prefix) and not prefix.lower().endswith(
            (".out", ".so", ".o", ".a", ".exe", ".elf", ".bin", ".dylib", ".dll")
        ):
            return None, None, text
        if prefix.startswith(".") and os.sep not in prefix:
            return None, None, text
        if "." not in prefix and os.sep not in prefix:
            return None, None, text
    if _is_file(prefix):
        return prefix, region(rest), None
    if "\n" in text or "," in prefix or "[" in text:
        return None, None, text
    if any(ch.isspace() for ch in prefix):
        return None, None, text
    return prefix, region(rest), None


def _is_file(text):
    if any(c.isspace() for c in text) or "," in text:
        return False
    if os.path.exists(text):
        return True
    return os.sep in text or text.startswith((".", "~"))


_DOTTED_KEYS = ("config.", "data.")


def embed(ns, help_text=None):
    def show_help(_line=None):
        print(help_text or "")

    if not getattr(sys.stdin, "isatty", lambda: False)():
        try:
            # pylint: disable-next=consider-using-with
            sys.stdin = open("/dev/tty", encoding="utf-8")
        except Exception:
            pass

    from IPython.terminal.embed import InteractiveShellEmbed

    ipshell = InteractiveShellEmbed(user_ns=ns, display_banner=False)
    ipshell.editing_mode = "vi"
    ipshell.register_magic_function(show_help, magic_kind="line", magic_name="help")
    ipshell()


def bench_snippet(raw, file=None, what="setup", noun="benchmark"):
    if raw is None:
        return None
    values = raw if isinstance(raw, (list, tuple)) else [raw]
    names = []
    for value in values:
        other, target, asm = bench_code(value)
        if other is not None:
            if file is None:
                raise SystemExit(
                    f"{what} {value!r} names a file, but the {noun} is a snippet"
                )
            if other != file:
                raise SystemExit(f"{what} {value!r} must be a symbol of {file!r}")
        name = target if target is not None else asm
        if name is not None:
            names.append(name)
    return names or None


def parse_target_args(
    parser,
    argv,
    *,
    config_keys,
    allow_mode,
    arch=None,
):
    from importlib import import_module

    def _module(name):
        return import_module(f"{__package__}.{name}")

    arch_module = _module("arch")
    bench_module = _module("bench")
    cfg_module = _module("cfg")
    core_module = _module("core")
    data_module = _module("data")
    get_arch = arch_module.arch
    backend_option_keys = bench_module._BACKEND_OPTION_KEYS
    backends = bench_module._BACKENDS
    branch_choices = bench_module._BRANCH_CHOICES
    cache_keys = bench_module._CACHE_KEYS
    default_bench = bench_module._DEFAULT_BENCH
    list_tops = bench_module._LIST_TOPS
    _backend_mode_map = bench_module._backend_mode_map
    _branch_value = bench_module._branch_value
    _canonical_data_reg_key = bench_module._canonical_data_reg_key
    _char_range_addrs = bench_module._char_range_addrs
    _deep_merge = cfg_module._deep_merge
    _is_mem_addr_key = bench_module._is_mem_addr_key
    _mem_entries = bench_module._mem_entries
    _merge_data = bench_module._merge_data
    _normalize_spec = bench_module._normalize_spec
    normalize_container = bench_module.normalize_container
    validate_spec = bench_module.validate_spec
    expand_config_args = cfg_module.expand_config_args
    _stable = core_module._stable
    loads_json = data_module.loads_json

    argv = expand_config_args(parser, argv, _DOTTED_KEYS)
    args, unknown = parser.parse_known_args(argv)
    config = copy.deepcopy(default_bench)
    explicit = set()
    arch = get_arch() if arch is None else arch

    def _cli_value(value):
        try:
            return parse_value(value)
        except ValueError as ex:
            parser.error(str(ex))
            return None

    def _store_mem_range(base_str, value, rest_hint=""):
        try:
            entries = list(_mem_entries(base_str, value))
        except ValueError as ex:
            parser.error(str(ex))
            return
        if not entries:
            parser.error(f"unknown data key: --data{rest_hint or base_str}")
            return
        chars = _char_range_addrs(base_str, value)
        if chars:
            data.setdefault("chars", set()).update(chars)
        for k, v in entries:
            data["mem"][k] = v

    def _apply_data_override(rest, value):
        bracket = rest.find("[")
        if bracket != -1 and rest.endswith("]"):
            ns = rest[:bracket]
            inner = rest[bracket + 1 : -1]
            if ns:
                parser.error(
                    f"unknown data key: --data{rest} "
                    "(use --data.rdi=.., --data.0x1000=.., --data[0x1000]=..)"
                )
                return
            if _is_mem_addr_key(inner):
                _store_mem_range(inner, value, rest)
            else:
                data["regs"][_canonical_data_reg_key(inner)] = value
            return
        if "." in rest:
            parser.error(
                f"unknown data key: --data.{rest} "
                "(use --data.rdi=.., --data.0x1000=.., --data[0x1000]=..)"
            )
            return
        if _is_mem_addr_key(rest):
            _store_mem_range(rest, value, rest)
            return
        data["regs"][_canonical_data_reg_key(rest)] = value

    def _expand_intermediate(top, cur):
        if top in cache_keys:
            if isinstance(cur, (int, float)) and not isinstance(cur, bool):
                return {"hit_rate": int(cur)}
            if isinstance(cur, str):
                table = (
                    arch._MEMORY_SHORTCUTS if top == "dcache" else arch._TIER_SHORTCUTS
                )
                shortcut = table.get(cur.strip().lower())
                if shortcut is None:
                    parser.error(
                        f"unknown cache shortcut {cur!r}; expected one of "
                        "'hot', 'warm', 'cool', 'cold'"
                    )
                if top == "dcache":
                    return {
                        ("L1" if tier == "L1d" else tier): rate
                        for tier, rate in shortcut.items()
                    }
                tier = {"icache": "L1i", "dtlb": "TLBd", "itlb": "TLBi"}[top]
                return {"hit_rate": shortcut[tier]}
        if top == "branch" and isinstance(cur, (str, bool)):
            if isinstance(cur, bool):
                prediction = "predictable" if cur else "unpredictable"
            else:
                prediction = _branch_value(cur)
                if prediction is None:
                    parser.error(
                        "branch prediction must be one of "
                        f"{', '.join(branch_choices)}, got {cur!r}"
                    )
            return {"prediction": prediction}
        return {}

    def _container_alternatives(key):
        entries = normalize_container(key, config.get(key))
        if not isinstance(entries, list):
            entries = [entries]
        return [
            copy.deepcopy(entry)
            if isinstance(entry, dict)
            else {"value": copy.deepcopy(entry)}
            for entry in entries
        ] or [{}]

    def _base_alternative(top, current):
        if isinstance(current, dict):
            return copy.deepcopy(current)
        if isinstance(current, (str, bool, int, float)):
            return dict(_expand_intermediate(top, current))
        return {}

    def _rate_dict(value):
        if isinstance(value, dict):
            return dict(value)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return {"hit_rate": int(value)}
        return {}

    def _address_alternative(top, parts, current, addr, value):
        base = _base_alternative(top, current)
        if top == "branch" and len(parts) == 2:
            nest = base.get(parts[1])
            nest = dict(nest) if isinstance(nest, dict) else {}
            nest[addr] = value
            base[parts[1]] = nest
            return base
        if top == "dcache" and len(parts) == 2:
            inner = _rate_dict(base.get(parts[-1]))
            inner[addr] = value
            base[parts[-1]] = inner
            return base
        base[addr] = value
        return base

    def _apply_container_sweep(parts, value):
        key, leaf, path = parts[0], parts[-1], parts[1:-1]
        out = []
        seen = set()
        for base in _container_alternatives(key):
            node = base
            for part in path:
                nxt = node.get(part)
                if not isinstance(nxt, dict):
                    nxt = {}
                    node[part] = nxt
                node = nxt
            node.pop(leaf, None)
            signature = _stable(base)
            if signature in seen:
                continue
            seen.add(signature)
            for item in value:
                concrete = copy.deepcopy(base)
                target = concrete
                for part in path:
                    target = target[part]
                target[leaf] = item
                out.append(concrete)
        config[key] = out

    def _pin_container(key):
        cur = config.get(key)
        if not isinstance(cur, list):
            return cur if isinstance(cur, dict) else {}
        first = cur[0] if cur else None
        while isinstance(first, list) and first:
            first = first[0]
        entry = dict(first) if isinstance(first, dict) else {}
        config[key] = [[entry]] if key == "thread" else [entry]
        return entry

    def _check_top(top):
        if top not in config_keys:
            parser.error(
                f"unknown argument: --config.{top} "
                f"(expected one of {', '.join(sorted(config_keys))})"
            )

    def _check_nested(top, leaf, parts=()):
        expected = {
            "thread": ("affinity", "priority", "numa"),
            "func": ("align", "order"),
            "code": ("align",),
            "stack": ("size", "align", "mode"),
            "heap": ("size", "mode"),
            "explore": (
                "steps",
                "states",
                "branches",
                "timeout",
                "projects_max",
                "explore_cache_max",
                "solve_cache_max",
                "static_table_cache_max",
            ),
        }.get(top)
        if expected is not None and leaf not in expected:
            parser.error(
                f"unknown argument: --config.{top}.{leaf} "
                f"(expected {', '.join(repr(e) for e in expected)})"
            )
        if top == "backend":
            name = leaf
            if name in ("seed", "samples"):
                if len(parts) > 2:
                    parser.error(f"unknown argument: --config.{'.'.join(parts)}")
                return
            if name == "iterations":
                if len(parts) >= 3 and parts[2] not in ("min", "max"):
                    parser.error(
                        f"unknown argument: --config.backend.iterations.{parts[2]} "
                        "(expected 'min' or 'max')"
                    )
                if len(parts) > 3:
                    parser.error(f"unknown argument: --config.{'.'.join(parts)}")
                return
            if name == "external":
                if len(parts) >= 3 and parts[2] not in ("lib", "stdout", "stderr"):
                    parser.error(
                        f"unknown argument: --config.backend.external.{parts[2]} "
                        "(expected 'lib', 'stdout' or 'stderr')"
                    )
                if len(parts) > 3:
                    parser.error(f"unknown argument: --config.{'.'.join(parts)}")
                return
            if name not in backends:
                parser.error(
                    f"unknown argument: --config.backend.{name} (expected "
                    f"{' or '.join(backends)}, one of "
                    f"seed, samples, iterations, external, or one of "
                    f"{', '.join(sorted(backend_option_keys))})"
                )
            if len(parts) >= 3 and parts[2] not in backend_option_keys:
                parser.error(
                    f"unknown argument: --config.backend.{name}.{parts[2]} "
                    f"(expected one of {', '.join(sorted(backend_option_keys))})"
                )
            if len(parts) > 3:
                parser.error(f"unknown argument: --config.{'.'.join(parts)}")

    def _apply_config_override(rest, value):
        bracket = rest.find("[")
        if bracket != -1 and rest.endswith("]"):
            key = rest[:bracket]
            addr = rest[bracket + 1 : -1]
            parts = [p for p in key.split(".") if p]
            if not parts:
                parser.error(f"unknown argument: --config.{rest}")
            _check_top(parts[0])
            explicit.add(parts[0])
            if len(parts) >= 2:
                _check_nested(parts[0], parts[1], parts)
            top = parts[0]
            if top not in ("branch",) + cache_keys:
                parser.error(
                    f"per-address overrides --config.{rest} are only supported "
                    "for branch and the cache/tlb keys "
                    "(e.g. --config.dcache.L1[0x1000]=hot)"
                )
            if top == "branch":
                if len(parts) > 2:
                    parser.error(f"unknown argument: --config.{rest}")
                if len(parts) == 2 and parts[1] not in ("mem", "regs"):
                    parser.error(
                        f"unknown argument: --config.branch.{parts[1]} "
                        "(expected 'mem' or 'regs')"
                    )
            elif top == "dcache":
                if len(parts) > 2:
                    parser.error(f"unknown argument: --config.{rest}")
                if len(parts) == 2 and parts[1] not in ("L1", "L2", "L3"):
                    parser.error(
                        f"unknown argument: --config.dcache.{parts[1]} "
                        "(expected 'L1', 'L2' or 'L3')"
                    )
            elif len(parts) > 1:
                parser.error(f"unknown argument: --config.{rest}")
            current = config.get(top)
            alternatives = current if isinstance(current, list) else [current]
            out = [
                _address_alternative(top, parts, alt, addr, value)
                for alt in alternatives
            ]
            config[top] = out if isinstance(current, list) else (out[0] if out else {})
            return
        parts = [p for p in rest.split(".") if p]
        if not parts:
            parser.error(f"unknown argument: --config.{rest}")
        _check_top(parts[0])
        explicit.add(parts[0])
        if len(parts) >= 2:
            _check_nested(parts[0], parts[1], parts)
        if parts[0] in (*list_tops, "thread"):
            if len(parts) == 1:
                config[parts[0]] = normalize_container(parts[0], value)
                return
            if isinstance(value, list) and parts[0] in (
                "code",
                "stack",
                "heap",
                "func",
            ):
                _apply_container_sweep(parts, value)
                return
            node = _pin_container(parts[0])
            for p in parts[1:-1]:
                nxt = node.get(p)
                if not isinstance(nxt, dict):
                    nxt = {}
                    node[p] = nxt
                node = nxt
            node[parts[-1]] = value
            return
        node = config
        for p in parts[:-1]:
            nxt = node.get(p)
            if not isinstance(nxt, dict):
                nxt = {} if nxt is None else _expand_intermediate(parts[0], nxt)
                node[p] = nxt
            node = nxt
        if (
            parts[0] == "dcache"
            and len(parts) == 2
            and parts[-1] == "hit_rate"
            and isinstance(node, dict)
        ):
            for tier in ("L1", "L2", "L3"):
                node.pop(tier, None)
        node[parts[-1]] = value

    data = {"regs": {}, "mem": {}}
    if getattr(args, "config", None):
        try:
            with open(args.config, encoding="utf-8") as f:
                loaded = loads_json(f.read())
        except OSError as ex:
            parser.error(f"cannot read --config {args.config!r}: {ex}")
        except ValueError as ex:
            parser.error(f"invalid JSON in --config {args.config!r}: {ex}")
        if not isinstance(loaded, dict):
            parser.error("config file must contain a JSON object")
        if "data" in loaded:
            parser.error(
                "config file must not contain 'data'; use --data instead (e.g. "
                "--data.rdi=15 or --data '{\"rdi\": 15}')"
            )
        explicit.update(loaded.keys())
        merged = _deep_merge(config, loaded)
        if _backend_mode_map(loaded.get("backend")):
            backend = merged["backend"]
            for name in backends:
                backend.pop(name, None)
        config = _normalize_spec(merged)

    for arg in unknown:
        if "=" not in arg:
            parser.error(f"unknown argument: {arg}")
        if arg.startswith("--data["):
            key, value = arg[len("--data") :].split("=", 1)
            if not key:
                parser.error(f"unknown argument: {arg}")
            _apply_data_override(key, _cli_value(value))
            continue
        if arg.startswith("--data."):
            key, value = arg[len("--data.") :].split("=", 1)
            if not key:
                parser.error(f"unknown argument: {arg}")
            _apply_data_override(key, _cli_value(value))
            continue
        if arg.startswith("--config."):
            key, value = arg[len("--config.") :].split("=", 1)
            if not key:
                parser.error(f"unknown argument: {arg}")
            _apply_config_override(key, _cli_value(value))
            continue
        parser.error(f"unknown argument: {arg}")

    flag_data = None
    if getattr(args, "data", None):
        raw_data = args.data
        if os.path.isfile(raw_data):
            try:
                with open(raw_data, encoding="utf-8") as f:
                    flag_data = loads_json(f.read())
            except OSError as ex:
                parser.error(f"cannot read --data {raw_data!r}: {ex}")
            except ValueError as ex:
                parser.error(f"invalid --data JSON in {raw_data!r}: {ex}")
        else:
            try:
                flag_data = loads_json(raw_data)
            except ValueError as ex:
                parser.error(f"invalid --data JSON: {ex}")
    try:
        validate_spec(config, allow_mode=allow_mode)
    except ValueError as ex:
        parser.error(str(ex))
    args.config = config
    args.config_explicit = tuple(sorted(explicit))
    has_data = bool((data.get("regs") or data.get("mem")) or flag_data)
    try:
        args.data = _merge_data(flag_data, data) if has_data else None
    except ValueError as ex:
        parser.error(str(ex))
    return args


def format_table(df):
    from importlib import import_module

    if df is None or not hasattr(df, "columns") or not hasattr(df, "copy"):
        return ""
    out = df.copy()
    for column in out.columns:
        if _is_state_col(column):
            out[column] = _format_state(out[column].tolist())
    data_module = import_module(f"{__package__}.data")
    return data_module.format_frame(out)


def _is_state_col(column):
    name = str(column)
    return name.startswith(("data.", "data[", "mem-"))


def _format_state(values):
    out = []
    for value in values:
        if value is None or (isinstance(value, float) and pd.isna(value)):
            out.append("")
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
