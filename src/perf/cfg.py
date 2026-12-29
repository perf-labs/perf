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

import argparse
import configparser
import copy
import functools
import json
import math
import os
import re
import sys
import sysconfig
from pathlib import Path
from types import FunctionType

__all__ = [
    "alpha_or_default",
    "alpha_value",
    "analyze_config",
    "apply_perfconfig",
    "backend_value",
    "benchmark_config",
    "benchmark_entry",
    "config_columns",
    "deep_merge",
    "default_stack_size",
    "event_defaults",
    "expand_config_args",
    "expand_perfconfig_aliases",
    "explore_branches_limit",
    "explore_config",
    "explore_default",
    "explore_defaults",
    "explore_float_value",
    "explore_int_value",
    "explore_states_limit",
    "explore_steps",
    "explore_time_budget_value",
    "groupby_default",
    "iterations_max",
    "iterations_min",
    "list_hint",
    "load_config_file",
    "normalize_config",
    "optimize_config",
    "parse_override_value",
    "parse_value",
    "perfconfig_aliases",
    "perfconfig_entries",
    "perfconfig_keys",
    "perfconfig_list",
    "perfconfig_scalar",
    "perfconfig_section",
    "perfconfig_value",
    "permutations_value",
    "plot_backend",
    "plot_config",
    "plot_flag",
    "power_value",
    "resamples_value",
    "resolve_config",
    "system_profile",
    "system_profile_overrides",
]

_PERFCONFIG = ".perfconfig"
_PERFCONFIG_COMMENTS = ("#", ";")
_GLOBAL_ALIASES = "perfconfig.global-aliases"
_INSTALLED_NAMES = ("perfconfig",)
_ALIAS_VALUE_KEYS = frozenset({"event", "sort-by", "sort_by", "group-by", "groupby"})
_ALIAS_VALUE_OPTIONS = frozenset(
    {"-e", "--event", "--sort-by", "sort-by", "--group-by", "group-by"}
)
_SPACE_SENTINEL = "\x1f"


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
    if v.startswith("(") and v.endswith(")") and "," in v:
        inner = v[1:-1].strip()
        if inner:
            return tuple(_parse_atom(x) for x in _split_seq(inner))
    if "," in v:
        return _split_top_level(v)
    if ":" in v and not v.startswith("["):
        key, value = v.split(":", 1)
        return {key.strip(): parse_value(value.strip())}
    return _parse_scalar(v)


def parse_override_value(text):
    raw = str(text)
    try:
        return json.loads(raw)
    except ValueError:
        return parse_value(raw)


def _perfconfig_file_signature(path=None):
    files = _perfconfig_files(path)
    return tuple((str(file), _perfconfig_stamp(file)) for file in files)


def _section_value(node, key, default=None):
    for part in str(key).split("."):
        if not isinstance(node, dict) or part not in node:
            return default
        node = node[part]
    return node


def perfconfig_entries(section, path=None):
    signature = _perfconfig_file_signature(path)
    return copy.deepcopy(_perfconfig_entries_cached(section, signature))


@functools.cache
def _perfconfig_entries_cached(section, signature):
    entries = {}
    for file, _stamp in signature:
        for key, value in _entries_from_file(section, file).items():
            entries[key] = copy.deepcopy(value)
    return entries


def perfconfig_aliases(path=None):
    signature = _perfconfig_file_signature(path)
    return dict(_perfconfig_aliases_cached(signature))


@functools.cache
def _perfconfig_aliases_cached(signature):
    aliases = {}
    for file, _stamp in signature:
        aliases.update(_aliases_from_file(file))
    return aliases


def perfconfig_section(section, path=None):
    signature = _perfconfig_file_signature(path)
    return copy.deepcopy(_perfconfig_section_cached(section, signature))


@functools.cache
def _perfconfig_section_cached(section, signature):
    aliases = dict(_perfconfig_aliases_cached(signature))
    return _section_from_entries(
        _perfconfig_entries_cached(section, signature), aliases
    )


def perfconfig_keys(section, key=None, path=None):
    value = (
        perfconfig_section(section, path)
        if key is None
        else perfconfig_value(section, key, path=path)
    )
    while isinstance(value, (list, tuple)) and value:
        value = value[0]
    return tuple(value.keys()) if isinstance(value, dict) else ()


def _is_original(fn):
    return (
        isinstance(fn, FunctionType)
        and fn.__module__ == __name__
        and fn.__qualname__ == fn.__name__
    )


def perfconfig_value(section, key, default=None, path=None):
    if _is_original(perfconfig_section):
        node = _perfconfig_section_cached(section, _perfconfig_file_signature(path))
        value = _section_value(node, key, default)
    else:
        value = _section_value(perfconfig_section(section, path), key, default)
    if isinstance(value, (dict, list, tuple, set)):
        return copy.deepcopy(value)
    return value


def perfconfig_scalar(section, key, default=None, path=None):
    value = perfconfig_value(section, key, path=path)
    if isinstance(value, list):
        return value[-1] if value else default
    return default if value is None else value


def perfconfig_list(section, key, default=None, path=None):
    value = perfconfig_value(section, key, path=path)
    if value is None:
        return list(default or ())
    if isinstance(value, list):
        return [str(item) for item in value]
    if isinstance(value, str):
        parts = _split_commas(value)
        if parts:
            return parts
        return [value] if value else list(default or ())
    return [value]


@functools.cache
def _benchmark_config_cached(signature):
    raw = _perfconfig_section_cached("benchmark", signature)
    return {
        key: value for key, value in raw.items() if key not in ("event", "mode", "arch")
    }


def benchmark_config(path=None):
    return copy.deepcopy(_benchmark_config_cached(_perfconfig_file_signature(path)))


def analyze_config(path=None):
    raw = perfconfig_section("analyze", path)
    out = benchmark_config(path)
    for key, value in raw.items():
        if key != "event":
            out[key] = copy.deepcopy(value)
    return out


def optimize_config(path=None):
    return copy.deepcopy(perfconfig_section("optimize", path))


def event_defaults(section="analyze", path=None):
    raw = perfconfig_value(section, "event", path=path)
    if raw is None:
        return []
    if isinstance(raw, list):
        return [str(item) for item in raw]
    return _split_commas(raw) if isinstance(raw, str) else [raw]


def explore_defaults(section="analyze", path=None):
    return _explore_defaults(section, path)


def explore_default(key, section="analyze", path=None):
    value = _explore_defaults(section, path).get(key)
    if value is None:
        raise ValueError(f"missing backend.explore.{key} in perfconfig")
    return value


def explore_config(config=None, section="analyze", path=None):
    merged = _explore_defaults(section, path)
    if isinstance(config, dict):
        backend = config.get("backend")
        if isinstance(backend, dict) and isinstance(backend.get("explore"), dict):
            merged.update(backend["explore"])
    return merged


def explore_int_value(config, key, default=None):
    values = explore_config(config)
    if default is None:
        default = explore_default(key)
    try:
        raw = values.get(key, default)
        if isinstance(raw, bool):
            raise TypeError
        number = int(raw, 0) if isinstance(raw, str) else int(raw)
    except (TypeError, ValueError):
        return int(default)
    if number < 0:
        return int(default)
    return number


def explore_float_value(config, key, default=None):
    values = explore_config(config)
    if default is None:
        default = explore_default(key)
    try:
        raw = values.get(key, default)
        if isinstance(raw, bool):
            raise TypeError
        number = float(raw)
    except (TypeError, ValueError):
        return float(default)
    if math.isnan(number) or number < 0:
        return float(default)
    return number


def explore_steps(config=None):
    try:
        return int(explore_int_value(config, "steps", explore_default("steps")))
    except ValueError:
        raise
    except Exception:
        return int(explore_default("steps"))


def explore_states_limit(config=None):
    try:
        return int(explore_int_value(config, "states", explore_default("states")))
    except ValueError:
        raise
    except Exception:
        return int(explore_default("states"))


def explore_branches_limit(config=None):
    try:
        return int(explore_int_value(config, "branches", explore_default("branches")))
    except ValueError:
        raise
    except Exception:
        return int(explore_default("branches"))


def explore_time_budget_value(config=None):
    try:
        return float(
            explore_float_value(config, "time_budget", explore_default("time_budget"))
        )
    except ValueError:
        raise
    except Exception:
        return float(explore_default("time_budget"))


@functools.cache
def _benchmark_entry_cached(key, signature):
    node = _perfconfig_section_cached("benchmark", signature)
    raw = _section_value(node, key)
    if isinstance(raw, list) and raw and isinstance(raw[0], dict):
        return raw[0]
    return {}


def benchmark_entry(key):
    if not _is_original(perfconfig_value):
        raw = perfconfig_value("benchmark", key)
        if isinstance(raw, list) and raw and isinstance(raw[0], dict):
            return copy.deepcopy(raw[0])
        return {}
    return copy.deepcopy(_benchmark_entry_cached(key, _perfconfig_file_signature()))


def default_stack_size():
    value = benchmark_entry("stack").get("size")
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    raise ValueError("missing stack.size in perfconfig")


def iterations_min():
    return int(perfconfig_value("benchmark", "backend.iterations.min"))


def iterations_max():
    return int(perfconfig_value("benchmark", "backend.iterations.max"))


def backend_value(backend, key):
    value = perfconfig_value("benchmark", f"backend.{backend}.{key}")
    if value is None:
        raise ValueError(f"missing backend.{backend}.{key} in perfconfig")
    return value


def list_hint(key):
    raw = perfconfig_value("benchmark", key)
    return str(raw) if raw is not None else "[]"


def alpha_value(alpha=None):
    if alpha is None:
        alpha = perfconfig_scalar("compare", "alpha")
    return float(alpha)


def alpha_or_default(alpha=None):
    if alpha is None:
        return perfconfig_scalar("compare", "alpha")
    return alpha


def power_value(power=None):
    if power is None:
        power = perfconfig_scalar("compare", "power")
    return float(power)


def resamples_value(resamples=None):
    if resamples is None:
        resamples = perfconfig_scalar("compare", "resamples")
    try:
        return int(resamples)
    except (TypeError, ValueError):
        return int(perfconfig_scalar("compare", "resamples"))


def permutations_value(permutations=None):
    if permutations is None:
        permutations = perfconfig_scalar("compare", "permutations")
    try:
        return int(permutations)
    except (TypeError, ValueError):
        return int(perfconfig_scalar("compare", "permutations"))


def system_profile(path=None):
    raw = perfconfig_entries("system", path).get("profile")
    if isinstance(raw, list):
        raw = raw[-1] if raw else None
    if raw is None:
        return None
    try:
        value = parse_value(str(raw))
    except ValueError:
        value = str(raw)
    return None if value is None else str(value)


def system_profile_overrides(path=None):
    out = {}
    for key, raw in perfconfig_entries("system", path).items():
        key = str(key)
        if not key.startswith("profile."):
            continue
        leaf = key[len("profile.") :]
        if not leaf:
            continue
        value = raw[-1] if isinstance(raw, list) and raw else raw
        if isinstance(value, str):
            try:
                value = parse_value(value)
            except ValueError:
                pass
            value = _normalize_perfconfig_value(value)
        out[leaf] = value
    return out


def plot_backend(config):
    return plot_config(config).get("backend")


def plot_flag(config, name):
    cfg = plot_config(config)
    if name not in cfg:
        raise ValueError(f"missing {name} in perfconfig [plot]")
    return bool(cfg[name])


def groupby_default(section="view", path=None):
    raw = perfconfig_value(section, "group-by", path=path)
    if isinstance(raw, list):
        raw = ",".join(str(item) for item in raw)
    if isinstance(raw, str):
        raw = expand_perfconfig_aliases(raw, path=path)
    return [part.strip() for part in str(raw or "").split(",") if part.strip()]


def config_columns(path=None):
    raw = perfconfig_aliases(path).get("config")
    if not raw:
        return []
    return [part.strip() for part in str(raw).split(",") if part.strip()]


def plot_config(config=None, path=None):
    raw = perfconfig_section("plot", path)
    base_raw = {
        key: value
        for key, value in raw.items()
        if key not in ("type", "group-by", "event", "sort-by", "sort_by")
    }
    base = normalize_config(base_raw)
    if config is None:
        return base
    user = normalize_config(config if isinstance(config, dict) else vars(config))
    return {**base, **user}


def expand_perfconfig_aliases(value, path=None, aliases=None):
    if aliases is None:
        aliases = perfconfig_aliases(path)
    value = str(value)
    if not aliases or "@" not in value:
        return value
    return ",".join(_alias_events(value, aliases, frozenset()))


def expand_config_args(parser, argv, dotted_keys=(), value_keys=()):
    if not dotted_keys:
        return list(argv)
    native = set()
    for action in getattr(parser, "_actions", ()):
        native.update(o.lstrip("-") for o in action.option_strings)
    reserved = tuple(str(key).rstrip(".") for key in dotted_keys if str(key))
    valued = tuple(str(key).strip() for key in value_keys if str(key).strip())
    out = []
    index = 0
    while index < len(argv):
        arg = argv[index]
        index += 1
        if arg == "--":
            out.append(arg)
            out.extend(argv[index:])
            break
        if not isinstance(arg, str) or not arg.startswith("--"):
            out.append(arg)
            continue
        if "=" not in arg:
            key = arg[2:]
            if key in valued and index < len(argv):
                value = argv[index]
                if not str(value).startswith("--"):
                    out.append(f"--config.{key}={value}")
                    index += 1
                    continue
            out.append(arg)
            continue
        body = arg[2:]
        key = body.split("=", 1)[0]
        if not key:
            out.append(arg)
            continue
        if any(
            key == name or key.startswith(name + ".") or key.startswith(name + "[")
            for name in reserved
        ):
            out.append(arg)
            continue
        if key in valued:
            out.append(f"--config.{body}")
            continue
        if "." not in key and "[" not in key and key in native:
            out.append(arg)
            continue
        out.append(f"--config.{body}")
    return out


def apply_perfconfig(
    parser,
    argv,
    command,
    config_path=None,
    *,
    section=None,
    options=None,
    prepend=False,
    skip=None,
):
    options = options or parser
    aliases = perfconfig_aliases(config_path)
    argv = _expand_cli_aliases(argv, aliases)
    if config_path is not None:
        path = Path(config_path)
        entries = _entries_from_file(section or command, path) if path.is_file() else {}
    else:
        entries = {}
        installed = _installed_perfconfig_path()
        for override in _override_perfconfig_files():
            if installed is not None and _same_path(override, installed):
                continue
            for key, value in _entries_from_file(section or command, override).items():
                entries[key] = copy.deepcopy(value)
    if not entries:
        return list(argv)
    argv = list(argv)
    given = _given(argv)
    pending = []
    tail = []
    for key, values in entries.items():
        if not _known(options, key):
            continue
        if not isinstance(values, list):
            values = [values]
        for value in values:
            if skip is not None and skip(key, value, command, given):
                continue
            if key == "event" and "list" in given and not ({"e", "event"} & given):
                continue
            if key in (
                "event",
                "e",
                "groupby",
                "group-by",
                "sort-by",
                "sort_by",
            ) or _option_name(options, key) in ("event", "group-by", "sort-by"):
                value = expand_perfconfig_aliases(value, aliases=aliases)
            if _aliases(options, key) & given:
                continue
            name = _option_name(options, key)
            if _optional_value(options, key):
                on = _truthy(value)
                if on is False:
                    continue
                if on is True:
                    tail.append(f"--{name}")
                else:
                    tail.append(f"--{name}={_native_value(value)}")
                continue
            if _flag_only(options, key):
                on = _truthy(value)
                if on is None:
                    parser.error(
                        f"invalid [{command}] {key} = {value!r}; expected a boolean "
                        "(true/false)"
                    )
                if on:
                    pending.append(f"--{name}")
                continue
            pending.append(f"--{name}={_native_value(value)}")
    if not pending and not tail:
        return list(argv)
    if prepend:
        result = [argv[0], *pending, *argv[1:]] if argv else list(pending)
    else:
        result = [*pending, *argv]
    if tail:
        if "--" in result:
            at = result.index("--")
            result[at:at] = tail
        else:
            result.extend(tail)
    return result


def normalize_config(config):
    return _flatten_config("", config, {})


def resolve_config(config, resolvers=None):
    if not isinstance(config, dict) or not resolvers:
        return copy.deepcopy(config)

    def _walk(value, path):
        if isinstance(value, dict):
            return {
                key: _walk(item, f"{path}.{key}" if path else str(key))
                for key, item in value.items()
            }
        if isinstance(value, (list, tuple)):
            return [_walk(item, path) for item in value]
        resolver = resolvers.get(path)
        if resolver is None:
            return value
        try:
            return resolver(value)
        except (TypeError, ValueError):
            return value

    return _walk(config, "")


def _split_commas(value):
    out, chunk, depth, quote = [], [], 0, None
    for ch in str(value):
        if quote:
            if ch == quote:
                quote = None
        elif ch in "'\"`":
            quote = ch
        elif ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth = max(0, depth - 1)
        if ch == "," and not depth and not quote:
            out.append("".join(chunk).strip())
            chunk = []
        else:
            chunk.append(ch)
    out.append("".join(chunk).strip())
    return [part for part in out if part]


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
    if len(text) >= 2 and text[0] == text[-1] and text[0] in ("'", '"'):
        return _parse_scalar(text)
    if text.startswith("{") and text.endswith("}"):
        return parse_value(text)
    if text.startswith("[") and text.endswith("]"):
        return [_parse_atom(y) for y in _split_seq(text[1:-1])]
    if "," in text:
        return [_parse_atom(y) for y in _split_top_level(text) if y.strip()]
    return _parse_scalar(text)


class _PerfconfigDict(dict):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.entries = []

    def __setitem__(self, key, value):
        if key not in self or isinstance(value, (list, type(None))):
            self.entries.append((key, value))
        super().__setitem__(key, value)


def _perfconfig_value(raw):
    if raw is None:
        return ""
    if isinstance(raw, list):
        return "\n".join(str(part) for part in raw).strip()
    return str(raw).strip()


def _perfconfig_path():
    try:
        current = Path.cwd().resolve()
        home = Path.home().resolve()
    except OSError:
        return None
    under_home = current == home or home in current.parents
    while True:
        candidate = current / _PERFCONFIG
        try:
            if candidate.is_file():
                return candidate
        except OSError:
            pass
        if current in (home, current.parent):
            break
        current = current.parent
    if not under_home:
        candidate = home / _PERFCONFIG
        try:
            if candidate.is_file():
                return candidate
        except OSError:
            pass
    return None


def _installed_perfconfig_path():
    return _installed_perfconfig_path_dynamic()


def _installed_perfconfig_path_dynamic():
    try:
        base = Path(__file__).resolve().parent
    except OSError:
        return None
    candidates = [base / name for name in _INSTALLED_NAMES]
    for idx in (2, 1):
        try:
            candidates.append(base.parents[idx] / "etc" / "perfconfig")
        except IndexError:
            pass
    try:
        data = Path(sysconfig.get_path("data"))
        candidates.extend(data / "perf" / name for name in _INSTALLED_NAMES)
    except Exception:
        pass
    for candidate in candidates:
        try:
            if candidate.is_file():
                return candidate
        except OSError:
            continue
    return None


@functools.cache
def _installed_perfconfig_path_cached():
    return _installed_perfconfig_path_dynamic()


def _same_path(left, right):
    try:
        return Path(left).resolve() == Path(right).resolve()
    except OSError:
        return False


def _add_config_file(files, candidate):
    if candidate is None:
        return
    try:
        is_file = Path(candidate).is_file()
    except OSError:
        is_file = False
    if is_file and not any(_same_path(candidate, item) for item in files):
        files.append(Path(candidate))


def _override_perfconfig_files(path=None):
    files = []
    _add_config_file(files, path if path is not None else _perfconfig_path())
    return files


@functools.cache
def _default_perfconfig_files_cached(
    _cwd, _home, installed, _cwd_fn, _home_fn, _is_file_fn, _path_fn, _installed_fn
):
    files = []
    if installed is not None:
        files.append(Path(installed))
    for candidate in _override_perfconfig_files():
        _add_config_file(files, candidate)
    return tuple(files)


def _perfconfig_files(path=None):
    if path is not None:
        return _override_perfconfig_files(path)
    try:
        cwd = str(Path.cwd())
    except OSError:
        cwd = None
    try:
        home = str(Path.home())
    except Exception:
        home = None
    installed = (
        _installed_perfconfig_path_cached()
        if _is_original(_installed_perfconfig_path)
        else _installed_perfconfig_path()
    )
    return list(
        _default_perfconfig_files_cached(
            cwd,
            home,
            str(installed) if installed is not None else None,
            getattr(Path.cwd, "__func__", Path.cwd),
            getattr(Path.home, "__func__", Path.home),
            getattr(Path.is_file, "__func__", Path.is_file),
            _perfconfig_path,
            _installed_perfconfig_path,
        )
    )


def _join_line_continuations(text):
    lines = str(text).splitlines(keepends=True)
    out = []
    pending = ""
    for line in lines:
        body = line.rstrip("\r\n")
        ending = line[len(body) :]
        stripped = body.rstrip()
        if stripped.endswith("\\"):
            piece = stripped[:-1]
            if pending:
                piece = piece.lstrip()
            pending += piece + " "
            continue
        if pending:
            out.append(pending + body.lstrip() + ending)
            pending = ""
        else:
            out.append(line)
    if pending:
        out.append(pending.rstrip())
    return "".join(out)


def _hoist_top_level_aliases(text):
    lines = text.splitlines(keepends=True)
    aliases = []
    out = []
    in_section = False
    for line in lines:
        stripped = line.strip()
        if stripped.startswith("["):
            in_section = True
        if not in_section and stripped.startswith("@") and "=" in stripped:
            alias = line.lstrip()
            aliases.append(alias if alias.endswith("\n") else f"{alias}\n")
            out.append("\n" if line.endswith("\n") else "")
        else:
            out.append(line)
    if not aliases:
        return text
    return f"[{_GLOBAL_ALIASES}]\n" + "".join(aliases) + "".join(out)


def _perfconfig_stamp(path):
    try:
        stat = os.stat(path)
    except OSError:
        return None
    return (stat.st_mtime_ns, stat.st_size, stat.st_ino)


def _perfconfig_parser_from_text(text, source="<config>"):
    parser = configparser.ConfigParser(
        interpolation=None,
        strict=False,
        comment_prefixes=_PERFCONFIG_COMMENTS,
        inline_comment_prefixes=_PERFCONFIG_COMMENTS,
        dict_type=_PerfconfigDict,
    )
    parser.read_string(
        _hoist_top_level_aliases(_join_line_continuations(text)),
        source=str(source),
    )
    return parser


@functools.cache
def _perfconfig_parser_cached(path, _mtime_ns, _size, _ino):
    try:
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
    except (UnicodeDecodeError, OSError):
        return None
    try:
        return _perfconfig_parser_from_text(text, source=path)
    except (configparser.Error, ValueError):
        return None


def _perfconfig_parser(path):
    stamp = _perfconfig_stamp(path)
    if stamp is None:
        return None
    return _perfconfig_parser_cached(str(path), *stamp)


def _history(parser, section):
    node = getattr(parser, "_sections", {}).get(section)
    history = getattr(node, "entries", None)
    if history is None:
        history = list(parser.items(section))
    return history


def _parser_entries(parser, section):
    if parser is None or not parser.has_section(section):
        return {}
    entries = {}
    for key, raw in _history(parser, section):
        value = _perfconfig_value(raw)
        key = str(key).strip()
        if not key or not value:
            continue
        if key in entries:
            previous = entries[key]
            if not isinstance(previous, list):
                entries[key] = [previous]
            entries[key].append(value)
        else:
            entries[key] = value
    return entries


def _entries_from_file(section, path):
    return _parser_entries(_perfconfig_parser(path), section)


def _parser_aliases(parser):
    if parser is None or not parser.has_section(_GLOBAL_ALIASES):
        return {}
    aliases = {}
    for key, raw in _history(parser, _GLOBAL_ALIASES):
        name = str(key).strip().removeprefix("@")
        value = _perfconfig_value(raw)
        if name and value:
            aliases[name.lower()] = value
    return aliases


def _aliases_from_file(path):
    return _parser_aliases(_perfconfig_parser(path))


def _normalize_perfconfig_value(value):
    if isinstance(value, dict):
        return {key: _normalize_perfconfig_value(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_normalize_perfconfig_value(item) for item in value]
    return value


def _parse_section_value(key, raw, aliases):
    text = str(raw)
    leaf = str(key).rsplit(".", maxsplit=1)[-1].lower()
    if leaf in _ALIAS_VALUE_KEYS and "@" in text:
        text = expand_perfconfig_aliases(text, aliases=aliases)
    try:
        value = parse_value(text)
    except Exception:
        value = text
    return _normalize_perfconfig_value(value)


def _section_from_entries(entries, aliases):
    out = {}
    for key, raw in entries.items():
        values = raw if isinstance(raw, list) else [raw]
        parsed = [_parse_section_value(key, value, aliases) for value in values]
        if len(parsed) == 1:
            value = parsed[0]
        elif str(key).rsplit(".", maxsplit=1)[-1].lower() in ("event",):
            value = []
            for item in parsed:
                if isinstance(item, list):
                    value.extend(item)
                else:
                    value.append(item)
        else:
            value = parsed
        _set_section_key(out, key, value)
    return out


def _pin_first(value):
    if isinstance(value, list):
        return [_pin_first(value[0])] if value else []
    return value


def _descend(node, part):
    child = node.get(part)
    if isinstance(child, list):
        child = _pin_first(child)
        node[part] = child
    target = child
    while isinstance(target, list) and target:
        target = target[0]
    if not isinstance(target, dict):
        target = {}
        if isinstance(child, list) and child:
            node[part] = child
        else:
            node[part] = target
    return target


def _set_section_key(out, key, value):
    parts = [part for part in str(key).split(".") if part]
    if not parts:
        return
    node = out
    for part in parts[:-1]:
        node = _descend(node, part)
    node[parts[-1]] = value


def _looks_like_json_object(text):
    return str(text).lstrip().startswith("{")


def _parse_config_text(text, label, is_json):
    if is_json:
        try:
            loaded = json.loads(text)
        except ValueError as ex:
            raise ValueError(f"invalid JSON in --config {label!r}: {ex}") from ex
        if not isinstance(loaded, dict):
            raise ValueError("config file must contain a JSON object")
        return loaded
    try:
        return _perfconfig_parser_from_text(text, source=label)
    except (configparser.Error, ValueError) as ex:
        raise ValueError(f"invalid perfconfig in --config {label!r}: {ex}") from ex


@functools.cache
def _config_file_cached(path, _mtime_ns, _size, _ino):
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            text = fh.read()
    except OSError as ex:
        return f"cannot read --config {path!r}: {ex}"
    is_json = Path(path).suffix.lower() == ".json" or _looks_like_json_object(text)
    try:
        return _parse_config_text(text, path, is_json)
    except ValueError as ex:
        return str(ex)


def load_config_file(source, section=None, *, ini_omit=()):
    if source is None:
        return {}
    label = str(source)
    if label == "-":
        text = sys.stdin.read()
        payload = _parse_config_text(text, label, _looks_like_json_object(text))
    else:
        stamp = _perfconfig_stamp(label)
        if stamp is not None:
            payload = _config_file_cached(label, *stamp)
            if isinstance(payload, str):
                raise ValueError(payload)
        elif label.lstrip().startswith(("{", "[")):
            payload = _parse_config_text(label, label, True)
        else:
            try:
                Path(label).read_text(encoding="utf-8", errors="replace")
            except OSError as ex:
                raise ValueError(f"cannot read --config {label!r}: {ex}") from ex
            raise ValueError(f"cannot read --config {label!r}")
    if isinstance(payload, dict):
        return copy.deepcopy(payload)
    parser = payload
    if section is None:
        names = [name for name in parser.sections() if name != _GLOBAL_ALIASES]
        if len(names) == 1:
            section = names[0]
        elif not names:
            return {}
        else:
            raise ValueError(
                f"perfconfig --config {label!r} has multiple sections; "
                "pass the command section matching the command"
            )
    if not section or not parser.has_section(section):
        raise ValueError(f"missing [{section}] section in --config {label!r}")
    aliases = dict(perfconfig_aliases())
    aliases.update(_parser_aliases(parser))
    loaded = _section_from_entries(_parser_entries(parser, section), aliases)
    omit = {str(key) for key in (ini_omit or ())}
    return {key: value for key, value in loaded.items() if key not in omit}


def _parse_explore_defaults(raw):
    out = {}
    if not isinstance(raw, dict):
        return out
    for key, value in raw.items():
        if key == "time_budget":
            try:
                out[key] = float(value)
            except (TypeError, ValueError):
                out[key] = value
        else:
            try:
                out[key] = int(value, 0) if isinstance(value, str) else int(value)
            except (TypeError, ValueError):
                out[key] = value
    return out


@functools.cache
def _explore_defaults_cached(section, signature):
    raw = _section_value(
        _perfconfig_section_cached(section, signature), "backend.explore"
    )
    return _parse_explore_defaults(raw)


def _explore_defaults(section, path=None):
    if not _is_original(perfconfig_value):
        return _parse_explore_defaults(
            perfconfig_value(section, "backend.explore", path=path)
        )
    return copy.deepcopy(
        _explore_defaults_cached(section, _perfconfig_file_signature(path))
    )


def _alias_events(value, aliases, seen):
    out = []
    for token in _split_commas(value):
        token = token.strip()
        if not token:
            continue
        if token.startswith("@"):
            name, sep, mods = token[1:].partition(":")
            key = name.lower()
            if key and key in aliases:
                if key in seen:
                    out.append(token)
                else:
                    parts = _alias_events(aliases[key], aliases, seen | {key})
                    if sep:
                        parts = [f"{part}:{mods}" for part in parts]
                    out.extend(parts)
                continue

        def _expand(match):
            key = match.group(1).lower()
            if key not in aliases or key in seen:
                return match.group(0)
            return ",".join(_alias_events(aliases[key], aliases, seen | {key}))

        segments = re.split(r"('[^']*'|\"[^\"]*\"|`[^`]*`)", token)
        for index, segment in enumerate(segments):
            if index % 2 == 0:
                segments[index] = re.sub(
                    r"@([A-Za-z_][A-Za-z0-9_-]*)", _expand, segment
                )
        out.append("".join(segments))
    return out


def _expand_cli_aliases(argv, aliases):
    if not aliases or not argv:
        return list(argv)
    out = []
    index = 0
    while index < len(argv):
        arg = argv[index]
        index += 1
        if arg == "--":
            out.append(arg)
            out.extend(argv[index:])
            break
        if arg in _ALIAS_VALUE_OPTIONS and index < len(argv):
            value = argv[index]
            index += 1
            if isinstance(value, str):
                out.extend([arg, expand_perfconfig_aliases(value, aliases=aliases)])
            else:
                out.extend([arg, value])
            continue
        if not isinstance(arg, str) or "@" not in arg:
            out.append(arg)
            continue
        if "=" in arg:
            key, value = arg.split("=", 1)
            name = key[2:] if key.startswith("--") else key
            if key in _ALIAS_VALUE_OPTIONS or name in ("event", "sort-by", "group-by"):
                out.append(f"{key}={expand_perfconfig_aliases(value, aliases=aliases)}")
            else:
                out.append(arg)
            continue
        if arg.startswith("-e") and len(arg) > 2:
            out.append(f"-e{expand_perfconfig_aliases(arg[2:], aliases=aliases)}")
            continue
        if arg.startswith("@") and not any(ch.isspace() or ch in "'\"`" for ch in arg):
            out.append(expand_perfconfig_aliases(arg, aliases=aliases))
            continue
        out.append(arg)
    return out


def _known(parser, key):
    for action in getattr(parser, "_actions", ()):
        if not action.option_strings:
            continue
        if action.dest == key or key in {o.lstrip("-") for o in action.option_strings}:
            return True
    return False


def _aliases(parser, key):
    aliases = {key}
    for action in getattr(parser, "_actions", ()):
        names = {o.lstrip("-") for o in action.option_strings}
        if action.dest == key or key in names:
            aliases |= names
            aliases.add(action.dest)
    return aliases


def _protect_option_spaces(argv):
    out = []
    for arg in argv:
        if isinstance(arg, str) and arg.startswith("--config.") and "=" in arg:
            out.append(arg.replace(" ", _SPACE_SENTINEL))
        else:
            out.append(arg)
    return out


def _restore_option_spaces(values):
    out = []
    for value in values:
        if isinstance(value, str) and _SPACE_SENTINEL in value:
            out.append(value.replace(_SPACE_SENTINEL, " "))
        else:
            out.append(value)
    return out


def _option_name(parser, key):
    for action in getattr(parser, "_actions", ()):
        if action.dest == key or key in {o.lstrip("-") for o in action.option_strings}:
            for option in action.option_strings:
                if option.startswith("--"):
                    return option.lstrip("-")
            if action.option_strings:
                return action.option_strings[0].lstrip("-")
    return key


def _flag_only(parser, key):
    return any(
        (
            action.dest == key
            or _option_name(parser, key)
            in {o.lstrip("-") for o in action.option_strings}
        )
        and isinstance(
            action,
            (
                getattr(argparse, "_StoreTrueAction"),
                getattr(argparse, "_StoreFalseAction"),
            ),
        )
        for action in getattr(parser, "_actions", ())
    )


def _optional_value(parser, key):
    return any(
        (
            action.dest == key
            or _option_name(parser, key)
            in {o.lstrip("-") for o in action.option_strings}
        )
        and action.nargs == "?"
        and action.const is not None
        for action in getattr(parser, "_actions", ())
    )


def _native_value(value):
    text = str(value).strip()
    if text.startswith("[") and text.endswith("]"):
        try:
            parsed = parse_value(text)
        except Exception:
            return text
        if isinstance(parsed, list):
            return ",".join(str(item) for item in parsed)
    return text


def _given(argv):
    given = set()
    for arg in argv:
        if arg == "--":
            break
        if arg.startswith("--"):
            given.add(arg[2:].split("=", 1)[0])
        elif arg.startswith("-") and len(arg) > 1:
            given.add(arg[:2].lstrip("-"))
    return given


def _truthy(value):
    text = str(value).strip().lower()
    if text in ("1", "true", "yes", "on"):
        return True
    if text in ("0", "false", "no", "off"):
        return False
    return None


def _has_dict(value):
    if isinstance(value, dict):
        return True
    if isinstance(value, (list, tuple)):
        return any(_has_dict(v) for v in value)
    return False


def _add_flat(out, column, value):
    if column not in out:
        out[column] = [value]
    elif isinstance(out[column], list):
        out[column].append(value)
    else:
        out[column] = [out[column], value]


def _dict_entries(values):
    out = []
    if isinstance(values, dict):
        return [values]
    for value in values if isinstance(values, (list, tuple)) else ():
        out.extend(_dict_entries(value))
    return out


def _flatten_config(prefix, node, out):
    for key, value in dict(node or {}).items():
        full = f"{prefix}.{key}" if prefix else str(key)
        if isinstance(value, dict):
            _flatten_config(full, value, out)
        elif _has_dict(value):
            for alt in _dict_entries(value):
                sub = {}
                _flatten_config("", alt, sub)
                for name, val in sub.items():
                    _add_flat(out, f"{full}.{name}", val)
        else:
            out[full] = value
    return out


def _deep_merge(base, override):
    if not isinstance(base, dict) or not isinstance(override, dict):
        return override
    out = dict(base)
    for key, val in override.items():
        if key in out and isinstance(out[key], dict) and isinstance(val, dict):
            out[key] = _deep_merge(out[key], val)
        else:
            out[key] = val
    return out


deep_merge = _deep_merge
