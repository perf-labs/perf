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
import re
from pathlib import Path

__all__ = [
    "apply_perfconfig",
    "expand_config_args",
    "expand_perfconfig_aliases",
    "normalize_config",
    "perfconfig_aliases",
    "perfconfig_entries",
    "resolve_config",
]

_PERFCONFIG = ".perfconfig"
_PERFCONFIG_COMMENTS = ("#", ";")
_GLOBAL_ALIASES = "perfconfig.global-aliases"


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
    while True:
        candidate = current / _PERFCONFIG
        try:
            if candidate.is_file():
                return candidate
        except OSError:
            pass
        if current in (home, current.parent):
            return None
        current = current.parent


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


def _perfconfig_parser(path):
    try:
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
    except (UnicodeDecodeError, OSError):
        return None
    parser = configparser.ConfigParser(
        interpolation=None,
        strict=False,
        comment_prefixes=_PERFCONFIG_COMMENTS,
        inline_comment_prefixes=_PERFCONFIG_COMMENTS,
        dict_type=_PerfconfigDict,
    )
    try:
        parser.read_string(_hoist_top_level_aliases(text), source=str(path))
    except (configparser.Error, ValueError):
        return None
    return parser


def _history(parser, section):
    node = getattr(parser, "_sections", {}).get(section)
    history = getattr(node, "entries", None)
    if history is None:
        history = list(parser.items(section))
    return history


def perfconfig_entries(section, path=None):
    path = Path(path) if path is not None else _perfconfig_path()
    if path is None or not path.is_file():
        return {}
    parser = _perfconfig_parser(path)
    if parser is None or not parser.has_section(section):
        return {}
    entries = {}
    for key, raw in _history(parser, section):
        value = _perfconfig_value(raw)
        if not key.strip() or not value:
            continue
        if key in entries:
            previous = entries[key]
            if not isinstance(previous, list):
                entries[key] = [previous]
            entries[key].append(value)
        else:
            entries[key] = value
    return entries


def perfconfig_aliases(path=None):
    path = Path(path) if path is not None else _perfconfig_path()
    if path is None or not path.is_file():
        return {}
    parser = _perfconfig_parser(path)
    if parser is None or not parser.has_section(_GLOBAL_ALIASES):
        return {}
    aliases = {}
    for key, raw in _history(parser, _GLOBAL_ALIASES):
        name = str(key).strip().removeprefix("@")
        value = _perfconfig_value(raw)
        if name and value:
            aliases[name.lower()] = value
    return aliases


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

        out.append(re.sub(r"@([A-Za-z_][A-Za-z0-9_-]*)", _expand, token))
    return out


def expand_perfconfig_aliases(value, path=None, aliases=None):
    if aliases is None:
        aliases = perfconfig_aliases(path)
    value = str(value)
    if not aliases or "@" not in value:
        return value
    return ",".join(_alias_events(value, aliases, frozenset()))


_ALIAS_VALUE_OPTIONS = frozenset(
    {"-e", "--event", "--sort-by", "sort-by", "--group-by", "group-by"}
)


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


def _known(parser, key, dotted_keys=()):
    if dotted_keys and key.startswith(dotted_keys):
        return True
    return any(
        action.dest == key or key in {o.lstrip("-") for o in action.option_strings}
        for action in getattr(parser, "_actions", ())
    )


def _aliases(parser, key, dotted_keys=()):
    if dotted_keys and key.startswith(dotted_keys):
        return {key}
    aliases = {key}
    for action in getattr(parser, "_actions", ()):
        names = {o.lstrip("-") for o in action.option_strings}
        if action.dest == key or key in names:
            aliases |= names
            aliases.add(action.dest)
    return aliases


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
    dotted_keys=(),
    config_keys=None,
):
    options = options or parser
    aliases = perfconfig_aliases(config_path)
    argv = _expand_cli_aliases(argv, aliases)
    entries = perfconfig_entries(section or command, config_path)
    if not entries:
        return list(argv)
    argv = list(argv)
    given = _given(argv)
    pending = []
    tail = []
    config_fallback = any(str(key).startswith("config.") for key in dotted_keys)
    for key, values in entries.items():
        if not isinstance(values, list):
            values = [values]
        for value in values:
            if str(key).startswith("config."):
                continue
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
            if not _known(options, key, dotted_keys):
                if not config_fallback:
                    continue
                top = str(key).split(".", 1)[0].split("[", 1)[0]
                if config_keys is not None and (
                    key not in config_keys and top not in config_keys
                ):
                    continue
                if key in given or f"config.{key}" in given:
                    continue
                pending.append(f"--config.{key}={value}")
                continue
            if _aliases(options, key, dotted_keys) & given:
                continue
            name = _option_name(options, key)
            if _optional_value(options, key):
                on = _truthy(value)
                if on is False:
                    continue
                if on is True:
                    tail.append(f"--{name}")
                else:
                    tail.append(f"--{name}={value}")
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
            pending.append(f"--{name}={value}")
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
