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
import functools
import inspect
import sys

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

__all__ = [
    "begin_stage",
    "end_stage",
    "Progress",
    "progress_stage",
    "set_label",
    "set_total",
    "stop_progress",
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

    def update(self, description):
        self._description = str(description)
        if self._bar is not None and self._task is not None:
            self._bar.update(self._task, description=escape(self._description))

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

    def begin(self, stage):
        if stage:
            stage = str(stage)
            self._description = f"{self._label}/{stage}" if self._label else stage
            if self._bar is not None and self._task is not None:
                self._bar.update(self._task, description=escape(self._description))
        if self._dynamic and (self._total or 0) < self._done + 1:
            self._total = self._done + 1
            self._push_total()

    def advance(self):
        self._done += 1
        if self._bar is not None and self._task is not None:
            self._bar.advance(self._task)

    def end(self):
        self.advance()

    @contextlib.contextmanager
    def stage(self, name):
        self.begin(name)
        yield
        self.advance()


def begin_stage(name):
    bar = _active_progress.get()
    if bar is not None:
        bar.begin(name)


def end_stage():
    bar = _active_progress.get()
    if bar is not None:
        bar.end()


def progress_stage(name):
    bar = _active_progress.get()
    if bar is None:
        return contextlib.nullcontext()
    return bar.stage(name)


def set_label(label):
    bar = _active_progress.get()
    if bar is not None:
        bar.set_label(label)


def set_total(total):
    bar = _active_progress.get()
    if bar is not None:
        bar.set_total(total)


def stop_progress():
    bar = _active_progress.get()
    if bar is not None:
        bar.__exit__(None, None, None)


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
