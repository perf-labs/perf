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

import os
import platform
import shutil
import threading
import urllib.request

from . import x86_64

__all__ = [
    "COLUMNS",
    "arch",
    "cache_dir",
    "costs",
    "download",
    "reset",
    "x86_64",
    "xml_path",
]

COLUMNS = x86_64.COLUMNS
_OFFLINE = x86_64._OFFLINE
_ARCHES = {
    "x86-64": x86_64,
    "x86_64": x86_64,
    "amd64": x86_64,
}
_UOPS_URL = "https://uops.info/instructions.xml"
_UOPS_XML = "PERF_UOPS_XML"
_UOPS_CACHE = "PERF_UOPS_CACHE"


def arch(name=None):
    if name is None:
        name = platform.machine()
    if name in _ARCHES.values():
        return name
    try:
        inner = getattr(name, "arch", None)
        if inner is not None:
            candidate = getattr(inner, "name", None)
            if isinstance(candidate, str) and candidate:
                name = candidate
            else:
                name = inner
        elif not isinstance(name, str):
            candidate = getattr(name, "name", None)
            if isinstance(candidate, str) and candidate:
                name = candidate
    except Exception:
        pass
    resolved_arch = _ARCHES.get(str(name).lower())
    if resolved_arch is None:
        raise ValueError(
            f"unsupported architecture {name!r}; supported: "
            f"{', '.join(sorted(_ARCHES))}"
        )
    return resolved_arch


def costs(insns, name=None, target=None):
    return arch(name).costs(insns, target=target)


def cache_dir():
    override = os.environ.get(_UOPS_CACHE)
    if override:
        return os.path.abspath(os.path.expanduser(override))
    base = os.environ.get("XDG_CACHE_HOME") or os.path.join(
        os.path.expanduser("~"), ".cache"
    )
    return os.path.join(base, "perf-labs", "uops.info")


def download(url, path):
    temporary = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"
    try:
        directory = os.path.dirname(path)
        if directory:
            os.makedirs(directory, exist_ok=True)
        request = urllib.request.Request(
            url, headers={"User-Agent": "perf-labs uops.info model"}
        )
        with urllib.request.urlopen(request, timeout=60) as source:
            with open(temporary, "wb") as target:
                shutil.copyfileobj(source, target, 1 << 20)
        os.replace(temporary, path)
        return True
    except Exception:
        return False
    finally:
        try:
            os.unlink(temporary)
        except OSError:
            pass


def xml_path():
    configured = os.environ.get(_UOPS_XML)
    if configured is not None:
        value = configured.strip()
        if value.lower() in _OFFLINE:
            return None
        if value.lower().startswith(("http://", "https://")):
            path = os.path.join(cache_dir(), "instructions.xml")
            if not os.path.isfile(path) and not download(value, path):
                return None
            return path
        path = os.path.abspath(os.path.expanduser(value))
        return path if os.path.isfile(path) else None
    path = os.path.join(cache_dir(), "instructions.xml")
    if not os.path.isfile(path) and not download(_UOPS_URL, path):
        return None
    return path


def reset():
    for module in set(_ARCHES.values()):
        reset_fn = getattr(module, "reset", None)
        if reset_fn is not None:
            reset_fn()
