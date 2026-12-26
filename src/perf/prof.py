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

import ctypes
import math
import mmap
import os
import shlex
import signal
import struct
import sys
import tempfile
import threading
from datetime import datetime

import meteorjson as orjson
import pandas as pd
from elftools.elf.elffile import ELFFile

from . import cfg as _cfg, info as _info
from .arch import arch as get_arch
from .bench import _id_hash
from .core import (
    _DURATION_TIME,
    _FORK_LOCK,
    _PTRACE_CONT,
    _PTRACE_DETACH,
    _PTRACE_O_TRACEEXEC,
    _PTRACE_SETOPTIONS,
    _PTRACE_TRACEME,
    _content_hash8,
    _split_list,
    choose_type,
    demangle as _demangle_sym,
    getregs,
    is_group,
    is_memory_event,
    open_counters,
    open_task_counters,
    ptrace,
    read_mem,
    remote_mmap,
    serialized,
    setregs,
    track_target_cpus,
    waitpid,
    with_leader,
    write_mem,
)
from .data import expand_aliases
from .exec import _elf_function_bounds, is_shared_library, resolve_exec
from .info import _region_offset, functions, perf_labels
from .util import (
    begin_stage,
    end_stage,
    region as _region,
    set_label,
    stop_progress,
    with_progress,
)

__all__ = [
    "RingReader",
    "load_bias",
    "measure_track_overhead",
    "profile",
]

_SIGSTOP = int(signal.SIGSTOP)
_MASK64 = 0xFFFFFFFFFFFFFFFF
_CALIBRATION_TRIALS = 64
_TRACK_KINDS = ("label", "func")
_TRACK_KIND_LABEL = "label"
_TRACK_KIND_FUNC = "func"
_PROFILE_LOCK = threading.RLock()
_TLS_TID_SCAN_MAX = 0x1000
_ARCH = get_arch()
_TLS_TID_OFF_DEFAULT = _ARCH._TLS_TID_OFF_DEFAULT
_serialized = serialized(_PROFILE_LOCK)
_fork_serialized = serialized(_FORK_LOCK)


def load_bias(pid, exec_path):
    with open(exec_path, "rb") as fh:
        elffile = ELFFile(fh)
        min_vaddr, is_pie = None, elffile.header["e_type"] == "ET_DYN"
        for seg in elffile.iter_segments():
            if seg["p_type"] != "PT_LOAD":
                continue
            v = int(seg["p_vaddr"])
            min_vaddr = v if min_vaddr is None else min(min_vaddr, v)
    if min_vaddr is None:
        raise ValueError("no PT_LOAD segments found")
    if not is_pie:
        return 0
    want = os.path.realpath(exec_path)
    with open(f"/proc/{int(pid)}/maps", encoding="utf-8") as fh:
        for line in fh:
            parts = line.split(None, 5)
            if len(parts) < 6:
                continue
            name = parts[5].strip()
            if name.endswith(" (deleted)"):
                name = name[: -len(" (deleted)")]
            try:
                path = os.path.realpath(name)
            except Exception:
                continue
            if path != want or not parts[1].startswith("r-x"):
                continue
            start = int(parts[0].split("-", maxsplit=1)[0], 16)
            off = int(parts[2], 16)
            return start - (min_vaddr + off)
    raise RuntimeError(f"executable mapping of {exec_path!r} not found in pid {pid}")


class RingReader:  # pylint: disable=too-few-public-methods
    def __init__(self, path_or_bytes, events):
        self.events = list(events or [])
        if isinstance(path_or_bytes, (bytes, bytearray)):
            self.blob = bytes(path_or_bytes)
            self.path = None
        else:
            self.blob = None
            self.path = str(path_or_bytes)

    def records(self):
        header = self._read(0, _ARCH._TRACK_RING_HDR_SIZE)
        if len(header) < _ARCH._TRACK_RING_HDR_SIZE:
            return []
        magic, ring_head, cap, stride, n_ev_file = struct.unpack_from(
            "<QQQQQ", header, 0
        )
        if magic != _ARCH._TRACK_RING_MAGIC or cap == 0 or stride == 0:
            return []
        cap, stride = int(cap), int(stride)
        count = min(int(ring_head), cap)
        if count <= 0:
            return []
        if int(n_ev_file) != len(self.events):
            raise ValueError(
                f"ring was recorded with {int(n_ev_file)} event(s), "
                f"but {len(self.events)} were given"
            )
        first = (int(ring_head) - count) % cap
        if first + count > cap:
            data = self._read(
                _ARCH._TRACK_RING_HDR_SIZE + first * stride, (cap - first) * stride
            )
            wrap = (count - cap + first) * stride
            data += self._read(_ARCH._TRACK_RING_HDR_SIZE, wrap)
        else:
            data = self._read(
                _ARCH._TRACK_RING_HDR_SIZE + first * stride, count * stride
            )
        base = _ARCH._TRACK_SLOT_EVENTS_OFF
        n_ev = len(self.events)
        out = []
        for seq in range(count):
            off = seq * stride
            if off + stride > len(data):
                break
            (mid32,) = struct.unpack_from("<I", data, off + _ARCH._TRACK_SLOT_ID_OFF)
            (s64,) = struct.unpack_from("<Q", data, off + _ARCH._TRACK_SLOT_SEQ_OFF)
            rec = {"point_id": mid32, "seq": s64}
            try:
                (tid32,) = struct.unpack_from(
                    "<I", data, off + _ARCH._TRACK_SLOT_TID_OFF
                )
            except Exception:
                tid32 = 0
            rec["tid"] = int(tid32)
            for i in range(n_ev):
                at = off + base + 8 * i
                if at + 8 > off + stride:
                    break
                (value,) = struct.unpack_from("<Q", data, at)
                rec[self.events[i]] = value
            out.append(rec)
        return out

    def _read(self, offset, size):
        if self.blob is not None:
            return self.blob[offset : offset + size]
        with open(self.path, "rb") as fh:
            fh.seek(offset)
            return fh.read(size)


@_serialized
@_fork_serialized
@with_progress(3, "profiling")
def profile(
    cmd,
    event=None,
    filter=None,
    buffer_size=None,
    quiet=False,  # pylint: disable=unused-argument
):
    if isinstance(cmd, str):
        cmd = shlex.split(cmd)
    elif isinstance(cmd, (bytes, bytearray)):
        cmd = [os.fsdecode(bytes(cmd))]
    elif isinstance(cmd, os.PathLike):
        cmd = [os.fspath(cmd)]
    cmd = [str(c) for c in cmd]
    if not cmd:
        raise ValueError("no command to track")
    if event is None:
        event = _cfg.perfconfig_value("profile", "event")
    event = expand_aliases(event)
    if filter is None:
        filter = _cfg.perfconfig_value("profile", "filter")
    if buffer_size is None:
        buffer_size = _cfg.perfconfig_scalar("profile", "buffer-size")
    set_label(cmd[0])
    if isinstance(buffer_size, bool):
        raise ValueError("buffer_size must be an integer >= 2")
    if isinstance(buffer_size, float) and not buffer_size.is_integer():
        raise ValueError("buffer_size must be an integer")
    try:
        buffer_size = int(buffer_size)
    except (TypeError, ValueError) as e:
        raise ValueError("buffer_size must be an integer") from e
    if buffer_size < 2:
        raise ValueError("buffer_size must be >= 2")
    exec_path = resolve_exec(cmd[0])
    if is_shared_library(exec_path):
        raise ValueError(
            f"cannot profile {cmd[0]!r}: it is a shared library; "
            "profile an executable instead (e.g. '-- /usr/bin/ls')"
        )
    ev_list = _split_list(event) or [_DURATION_TIME]
    memory = [e for e in ev_list if is_memory_event(e)]
    if memory:
        raise ValueError(
            "memory events are benchmark-only and cannot be profiled with "
            f"perf profile: {', '.join(str(e) for e in memory)}"
        )
    ev_list = with_leader(ev_list)
    try:
        _force_typ = choose_type(ev_list)
    except Exception:
        _force_typ = None
    _is_group = is_group(ev_list)
    begin_stage("resolve")
    selected = _resolve_track_points(exec_path, filter)
    if not selected:
        if filter:
            raise SystemExit("no track points left after applying --filter")
        target_name = _cfg.perfconfig_value("profile", "filter")
        if isinstance(target_name, list) and target_name:
            target_name = target_name[-1]
        raise SystemExit(
            f"no {str(target_name)!r} found in {exec_path!r}; "
            'pass filter= (e.g. filter=["hot"] or filter=["hot_begin..hot_end"]) '
            "or --filter on the CLI (e.g. --filter fizz_buzz)"
        )
    _validate_track_points(exec_path, selected)
    end_stage()
    begin_stage("setup")
    ring_fd, ring_path = tempfile.mkstemp(prefix="perf-track-", suffix=".ring")
    try:
        try:
            os.set_inheritable(ring_fd, True)
        except Exception:
            pass
        lay = _init_ring_file(ring_path, ev_list, buffer_size)

        pid = os.fork()
    except Exception:  # pragma: no cover
        try:
            os.close(ring_fd)
        except Exception:
            pass
        try:
            os.unlink(ring_path)
        except Exception:
            pass
        raise
    if pid == 0:
        try:
            os.set_inheritable(ring_fd, True)
            ptrace(_PTRACE_TRACEME, 0, 0, 0)
            os.kill(os.getpid(), _SIGSTOP)
            os.execv(exec_path, cmd)
        except Exception:
            os._exit(127)

    failed = False
    old_sigterm = None
    old_sighup = None
    counters = []
    _old_affinity = None
    _child_cpu = None
    overhead = _zero_overhead(ev_list)
    died_signal = False
    try:
        try:
            old_sigterm = signal.getsignal(signal.SIGTERM)
            signal.signal(signal.SIGTERM, _interrupt_handler)
        except (OSError, ValueError):
            old_sigterm = None
        try:
            old_sighup = signal.getsignal(signal.SIGHUP)
            signal.signal(signal.SIGHUP, _interrupt_handler)
        except (OSError, ValueError):
            old_sighup = None
        waitpid(pid)
        ptrace(_PTRACE_SETOPTIONS, pid, 0, _PTRACE_O_TRACEEXEC)
        ptrace(_PTRACE_CONT, pid, 0, 0)
        waitpid(pid)
        entry = int(_ARCH.read_ip(getregs(pid)))
        saved_entry = read_mem(pid, entry, 8)
        write_mem(pid, entry, _ARCH._INT3_OP)
        ptrace(_PTRACE_CONT, pid, 0, 0)
        waitpid(pid)
        frozen = getregs(pid)
        _ARCH.write_ip(frozen, entry)
        setregs(pid, frozen)
        bias = load_bias(pid, exec_path)
        try:
            _tid_off = _tls_tid_offset(pid, int(_ARCH.read_thread_pointer(frozen)), pid)
        except Exception:
            _tid_off = None
        if _tid_off is None and all(
            str(pt.get("kind", "label")) == "label" for pt in selected
        ):
            _tid_off = _TLS_TID_OFF_DEFAULT
        pic, angr_base = _info._pic_base(exec_path)

        def _runtime(addr):
            link = int(addr) - angr_base if pic else int(addr)
            return link + bias

        _old_affinity = None
        _target_cpus = track_target_cpus(_force_typ)
        _child_cpu = None
        if _target_cpus:
            try:
                _old_affinity = sorted(os.sched_getaffinity(0))
            except OSError:
                _old_affinity = None
            try:
                _parent_cpu = _target_cpus[0]
                _child_cpu = (
                    _target_cpus[1] if len(_target_cpus) > 1 else _target_cpus[0]
                )
                try:
                    os.sched_setaffinity(0, {_parent_cpu})
                except OSError:
                    pass
                try:
                    os.sched_setaffinity(pid, {_child_cpu})
                except OSError:
                    _child_cpu = None
            except Exception:
                _child_cpu = None

        counters, indices = [], []
        overhead = _zero_overhead(ev_list)
        try:
            counters, indices = open_task_counters(
                ev_list,
                _force_typ,
                _is_group,
                pid,
                anchor=entry,
            )

            try:
                overhead = measure_track_overhead(
                    ev_list,
                    _force_typ,
                    _is_group,
                    layout=lay,
                    cpu=_child_cpu,
                    tid_off=_tid_off,
                )
            except Exception as ex:  # pragma: no cover
                _warn_calibration(ex)
                overhead = _zero_overhead(ev_list)
            for c in counters:
                try:
                    c.enable()
                except Exception as ex:
                    raise SystemExit(
                        f"cannot enable counter for {ev_list!r}: {ex}"
                    ) from ex
            remote = remote_mmap(
                pid, lay["total"], fd=ring_fd, shared=True, anchor=entry
            )
            cave = _find_cave(pid, exec_path, bias, entry)

            shadow_top = 0
            if any(str(pt.get("kind", "label")) == "func_entry" for pt in selected):
                if _tid_off is None:
                    _slots = 65536
                    _size = ((_slots * 8 + 8 + 0xFFF) & ~0xFFF) or 0x1000
                    shadow_base = remote_mmap(pid, _size, anchor=entry)
                    shadow_top = int(shadow_base)
                    write_mem(pid, shadow_top, struct.pack("<Q", shadow_base + 8))
                else:
                    _nstacks = int(_ARCH._SHADOW_NSTACKS)
                    _depth = int(_ARCH._SHADOW_DEPTH)
                    _tops_size = _nstacks * 8
                    _stacks_size = _nstacks * _depth * 8
                    _size = ((_tops_size + _stacks_size + 0xFFF) & ~0xFFF) or 0x1000
                    shadow_base = remote_mmap(pid, _size, anchor=entry)
                    shadow_top = int(shadow_base)
                    _data_base = shadow_base + _tops_size
                    for _i in range(_nstacks):
                        _top = _data_base + _i * _depth * 8
                        write_mem(
                            pid,
                            shadow_top + _i * 8,
                            struct.pack("<Q", _top),
                        )
            end_stage()
            begin_stage("patch")

            tramp_addrs, blobs = [None] * len(selected), [None] * len(selected)
            cursor = cave
            func_exit_addr = {}
            for mid, pt in enumerate(selected):
                if str(pt.get("kind", "label")) != "func_exit":
                    continue
                blob = _ARCH.build_profile_func_exit(
                    mid,
                    ev_list,
                    indices,
                    remote,
                    cursor,
                    lay,
                    shadow_top=shadow_top,
                    tid_off=_tid_off,
                )
                blobs[mid] = (cursor, blob)
                tramp_addrs[mid] = cursor
                try:
                    func_exit_addr[str(pt.get("func", ""))] = cursor
                except Exception:
                    pass
                cursor += (len(blob) + 15) & ~15
            patch_len_by_mid = {}
            func_bounds = _elf_function_bounds(exec_path)
            for mid, pt in enumerate(selected):
                kind = str(pt.get("kind", "label"))
                if kind == "func_exit":
                    continue
                rt = _runtime(pt["addr"])
                try:
                    live = read_mem(pid, rt, 32)
                except OSError:
                    try:
                        live = read_mem(pid, rt, 16)
                    except OSError as ex:
                        raise SystemExit(
                            f"cannot read patch address {rt:#x} "
                            f"for {pt.get('name', '?')!r}: {ex}"
                        ) from ex
                try:
                    patch_len, _ins = _ARCH.detour_patch_len(live, rt)
                except Exception as ex:
                    raise SystemExit(
                        f"cannot detour {pt.get('name', '?')!r} at {rt:#x}: {ex}"
                    ) from ex
                pt_end = pt.get("end")
                if pt_end is not None:
                    try:
                        end_rt = _runtime(pt_end)
                    except Exception:  # pragma: no cover
                        end_rt = None
                    if end_rt is not None and rt + int(patch_len) > end_rt:
                        raise SystemExit(
                            f"track point {pt.get('name', '?')!r} at {rt:#x} "
                            f"needs {int(patch_len)} byte(s) but its region ends "
                            f"at {end_rt:#x}; pick a larger region"
                        )
                if func_bounds:
                    link_addr = (
                        int(pt["addr"]) - int(angr_base) if pic else int(pt["addr"])
                    )
                    _validate_patch_bounds(
                        pt, link_addr, patch_len, func_bounds, int(bias)
                    )
                if kind == "func_entry":
                    exit_addr = func_exit_addr.get(str(pt.get("func", "")), 0)
                    if not exit_addr:
                        raise SystemExit(
                            f"no exit trampoline for function {pt.get('func', '?')!r}"
                        )
                    if abs(cursor - rt) >= 2**31 - 256:
                        raise SystemExit(
                            f"function {pt.get('func', '?')!r} too far "
                            "from trampoline cave (>2G)"
                        )
                    try:
                        blob = _ARCH.build_profile_func_entry_raw(
                            mid,
                            ev_list,
                            indices,
                            remote,
                            cursor,
                            rt,
                            patch_len,
                            live,
                            lay,
                            shadow_top=shadow_top,
                            exit_addr=exit_addr,
                            tid_off=_tid_off,
                        )
                    except Exception as ex:
                        raise SystemExit(
                            f"cannot detour function {pt.get('func', '?')!r} "
                            f"entry at {rt:#x}: {ex}"
                        ) from ex
                else:
                    if abs(cursor - rt) >= 2**31 - 256:
                        raise SystemExit(
                            f"patch address {rt:#x} too far from trampoline cave (>2G)"
                        )
                    try:
                        blob = _ARCH.build_profile_detour_raw(
                            mid,
                            ev_list,
                            indices,
                            remote,
                            cursor,
                            rt,
                            patch_len,
                            live,
                            lay,
                            tid_off=_tid_off,
                        )
                    except Exception as ex:
                        raise SystemExit(
                            f"cannot detour {pt.get('name', '?')!r} at {rt:#x}: {ex}"
                        ) from ex
                blobs[mid] = (cursor, blob)
                tramp_addrs[mid] = cursor
                cursor += (len(blob) + 15) & ~15
                patch_len_by_mid[mid] = int(patch_len)

            _ranges = []
            for mid, pt in enumerate(selected):
                kind = str(pt.get("kind", "label"))
                if kind == "func_exit":
                    continue
                rt = _runtime(pt["addr"])
                plen = int(patch_len_by_mid.get(mid, _ARCH._PATCH_SIZE))
                _ranges.append((rt, rt + plen, pt.get("name", "?")))
            _ranges.sort()
            for (a0, a1, n0), (b0, b1, n1) in zip(_ranges, _ranges[1:]):
                if b0 < a1:
                    raise SystemExit(
                        f"track points {n0!r} and {n1!r} overlap "
                        f"({a0:#x}..{a1:#x} vs {b0:#x}..{b1:#x}); "
                        "pick non-overlapping addresses"
                    )
            write_mem(pid, entry, saved_entry)
            for addr, blob in [b for b in blobs if b is not None]:
                write_mem(pid, addr, blob)
            for mid, pt in enumerate(selected):
                kind = str(pt.get("kind", "label"))
                if kind == "func_exit":
                    continue
                rt = _runtime(pt["addr"])
                taddr = tramp_addrs[mid]
                write_mem(pid, rt, _ARCH.patch_jmp(rt, taddr))
                plen = int(patch_len_by_mid.get(mid, _ARCH._PATCH_SIZE))
                if plen > _ARCH._PATCH_SIZE:
                    write_mem(
                        pid,
                        rt + _ARCH._PATCH_SIZE,
                        get_arch().nop_bytes(plen - _ARCH._PATCH_SIZE),
                    )
            setregs(pid, frozen)
            end_stage()
            stop_progress()

            ptrace(_PTRACE_DETACH, pid, 0, 0)
            try:
                _, status = os.waitpid(pid, 0)
            except ChildProcessError:
                status = None
            if status is not None:
                try:
                    if os.WIFSIGNALED(status):
                        died_signal = True
                        print(
                            f"the tracked process died on signal "
                            f"{os.WTERMSIG(status)}; showing partial results",
                            file=sys.stderr,
                        )
                    elif os.WIFEXITED(status) and os.WEXITSTATUS(status) != 0:
                        print(
                            f"the tracked process exited with status "
                            f"{os.WEXITSTATUS(status)}; showing partial results",
                            file=sys.stderr,
                        )
                except Exception:
                    pass
        finally:
            for c in counters:
                try:
                    try:
                        c.disable()
                    finally:
                        c.close()
                except Exception:
                    pass
            if _old_affinity is not None:
                try:
                    os.sched_setaffinity(0, set(_old_affinity))
                except OSError:
                    pass
        df = _dump_results(
            ring_path,
            ev_list,
            exec_path,
            cmd,
            selected,
            overhead,
            drop_last=died_signal,
        )
        return df
    except KeyboardInterrupt:  # pragma: no cover
        failed = True

        try:
            os.kill(pid, signal.SIGKILL)
        except Exception:
            pass
        try:
            os.waitpid(pid, 0)
        except Exception:
            pass
        try:
            _dump_results(
                ring_path,
                ev_list,
                exec_path,
                cmd,
                selected,
                overhead,
                drop_last=True,
                open_ended=True,
            )
        except Exception:
            pass
        raise
    except BaseException:  # pragma: no cover
        failed = True
        raise
    finally:
        stop_progress()
        for _sig, _old in (
            (signal.SIGTERM, old_sigterm),
            (signal.SIGHUP, old_sighup),
        ):
            if _sig is None or _old is None:
                continue
            try:
                signal.signal(_sig, _old)
            except (OSError, ValueError):
                pass
        if failed and pid is not None:
            try:
                os.kill(pid, signal.SIGKILL)
            except Exception:
                pass
            try:
                os.waitpid(pid, 0)
            except Exception:
                pass
        try:
            os.close(ring_fd)
        except Exception:
            pass
        try:
            os.unlink(ring_path)
        except OSError:
            pass


@_fork_serialized
def measure_track_overhead(
    ev_list,
    force_typ=None,
    group=False,
    trials=None,
    layout=None,
    cpu=None,
    tid_off=None,
):
    ev_list = list(ev_list or [])
    if not ev_list:
        return {}
    if cpu is None:
        try:
            cpu = sorted(os.sched_getaffinity(0))[0]
        except OSError:
            cpu = None
    try:
        rfd, wfd = os.pipe()
    except OSError:
        return _zero_overhead(ev_list)
    pid = os.fork()
    if pid == 0:
        try:
            try:
                os.close(rfd)
            except Exception:
                pass
            if cpu is not None:
                try:
                    os.sched_setaffinity(0, {int(cpu)})
                except (OSError, ValueError, TypeError):
                    pass
            oh = _calibrate_overhead(
                ev_list,
                force_typ,
                bool(group),
                trials,
                layout=layout,
                tid_off=tid_off,
            )
            payload = orjson.dumps(
                {
                    k: {str(e): int(oh.get(k, {}).get(e, 0)) for e in ev_list}
                    for k in _TRACK_KINDS
                }
            )
            try:
                os.write(wfd, payload)
            except Exception:
                pass
        except BaseException:
            pass
        finally:
            try:
                os.close(wfd)
            except Exception:
                pass
        os._exit(0)
    try:
        os.close(wfd)
    except Exception:
        pass
    blob = b""
    try:
        while True:
            try:
                chunk = os.read(rfd, 65536)
            except OSError:
                break
            if not chunk:
                break
            blob += chunk
    finally:
        try:
            os.close(rfd)
        except Exception:
            pass
        try:
            _, status = os.waitpid(pid, 0)
        except Exception:
            status = None
    if status is not None:
        try:
            if os.WIFSIGNALED(status):
                _warn_calibration(
                    "the calibration harness died "
                    f"on signal {os.WTERMSIG(status)}; using zero overhead"
                )
                return _zero_overhead(ev_list)
            if os.WIFEXITED(status) and os.WEXITSTATUS(status) != 0:
                _warn_calibration(
                    "the calibration harness exited with "
                    f"status {os.WEXITSTATUS(status)}; using zero overhead"
                )
                return _zero_overhead(ev_list)
        except Exception:
            pass
    try:
        parsed = orjson.loads(blob or b"{}")
    except Exception as ex:
        _warn_calibration(ex)
        return _zero_overhead(ev_list)
    if not parsed:
        _warn_calibration("the calibration harness returned no data")
        return _zero_overhead(ev_list)
    return {
        k: {e: int(parsed.get(k, {}).get(str(e), 0)) for e in ev_list}
        for k in _TRACK_KINDS
    }


def _discover_tls_tid_offset(pid, fs_base, tid):
    try:
        base = int(fs_base)
        want = int(tid) & 0xFFFFFFFF
    except (TypeError, ValueError):
        return None
    if base <= 0:
        return None
    try:
        blob = read_mem(pid, base, _TLS_TID_SCAN_MAX)
    except OSError:
        return None
    if len(blob) < 4:
        return None
    hits = []
    for off in range(0, len(blob) - 3, 4):
        try:
            (val,) = struct.unpack_from("<I", blob, off)
        except Exception:
            continue
        if int(val) == want:
            hits.append(off)
            if len(hits) > 1:
                break
    if len(hits) == 1:
        return hits[0]
    return None


def _tls_tid_offset(pid, fs_base, tid):
    return _discover_tls_tid_offset(pid, fs_base, tid)


def _find_trackable(exec_path, with_functions=True):
    if with_functions:
        import angr

        project = angr.Project(
            resolve_exec(exec_path), auto_load_libs=False, load_debug_info=False
        )
    else:
        project = _info.elf_project(exec_path)
    lbls = [{"name": name, "addr": int(addr)} for name, addr in perf_labels(project)]
    funcs = {}
    if with_functions:
        try:
            found, _ = functions(project)
        except Exception:
            found = {}
        raw = {}
        for name, bounds in (found or {}).items():
            try:
                start, end = int(bounds[0]), int(bounds[1])
            except (TypeError, ValueError, IndexError):
                continue
            if end <= start:
                continue
            raw[str(name)] = (start, end)
        seen_ranges = set()
        for name in sorted(raw, key=lambda n: ("_Z" in n, n)):
            bounds = raw[name]
            key = (int(bounds[0]), int(bounds[1]))
            if key in seen_ranges:
                continue
            seen_ranges.add(key)
            try:
                disp = _demangle_sym(name)
            except Exception:
                disp = str(name)
            funcs[str(disp)] = (int(bounds[0]), int(bounds[1]))
    return {"labels": lbls, "functions": funcs}


def _parse_hex_addr(expr):
    try:
        s = str(expr).strip()
    except Exception:
        return None
    if not s:
        return None
    try:
        v = int(s, 0)
    except (TypeError, ValueError):
        return None

    if (
        s.lower().startswith("0x")
        or s.lower().startswith("0o")
        or s.lower().startswith("0b")
    ):
        return v

    try:
        if s.isdigit():
            return v
    except Exception:
        pass
    return None


def _match_function(name, funcs):
    if not name or not funcs:
        return None
    s = str(name).strip()
    if not s:
        return None
    if s in funcs:
        return s
    short = s.split("(", maxsplit=1)[0].strip()
    if short and short in funcs and short != s:
        return short
    try:
        dem_s = _demangle_sym(s)
    except Exception:
        dem_s = s
    try:
        dem_short = _demangle_sym(short) if short else short
    except Exception:
        dem_short = short
    exact = []
    loose = []
    try:
        items = list(funcs)
    except Exception:
        return None
    for fname in items:
        try:
            dem = _demangle_sym(fname)
        except Exception:
            dem = fname
        if dem in (s, short, dem_s, dem_short):
            exact.append(fname)
            continue
        try:
            base = str(fname).split("(", maxsplit=1)[0].strip()
        except Exception:
            base = ""
        try:
            dem_base = str(dem).split("(", maxsplit=1)[0].strip()
        except Exception:
            dem_base = ""
        if base in (short, dem_short) or dem_base in (short, dem_short):
            loose.append(fname)
    for cands in (exact, loose):
        if not cands:
            continue
        try:
            uniq = {tuple(funcs[c]) for c in cands}
        except Exception:
            uniq = set()
        if len(uniq) == 1:
            return cands[0]
        return None
    return None


def _resolve_single_side(side, lbls, funcs=None, for_begin=True, _offset=False):
    s = str(side).strip() if side is not None else ""
    if not s:
        return None
    for lb in (lbls or []) if for_begin else reversed(lbls or []):
        if str(lb.get("name", "")) == s:
            return {"name": s, "addr": int(lb["addr"]), "kind": "label"}
    hexed = _parse_hex_addr(s)
    if hexed is not None:
        return {"name": s, "addr": int(hexed), "kind": "label"}
    if funcs:
        try:
            fmatch = _match_function(s, funcs)
        except Exception:
            fmatch = None
        if fmatch is not None:
            try:
                start, end = funcs[fmatch]
                addr = int(start) if for_begin or _offset else int(end)
            except (TypeError, ValueError):
                return None
            return {"name": s, "addr": addr, "kind": "label"}
    offset = _region_offset(s)
    if offset is None:
        return None
    name, delta = offset
    resolved = _resolve_single_side(
        name, lbls, funcs, for_begin=for_begin, _offset=True
    )
    if resolved is None:
        return None
    return {**resolved, "name": s, "addr": int(resolved["addr"]) + delta}


def _resolve_track_points(exec_path, patterns):
    real = resolve_exec(exec_path)
    if patterns is None or (isinstance(patterns, (list, tuple)) and not patterns):
        patterns = _cfg.perfconfig_value("profile", "filter")
        if isinstance(patterns, list):
            patterns = list(patterns)
        else:
            patterns = [patterns]
    if isinstance(patterns, str):
        patterns = [patterns]
    elif (
        isinstance(patterns, tuple)
        and len(patterns) == 2
        and all(isinstance(x, str) for x in patterns)
    ):
        patterns = [patterns]
    pats = []
    for p in patterns or []:
        if p is None:
            continue
        if isinstance(p, (list, tuple)):
            parts = [str(x).strip() if x is not None else "" for x in p]
            if len(parts) != 2 or not all(parts):
                raise ValueError(
                    f"invalid filter {p!r}; expected 'name', ('begin', 'end') "
                    "or 'begin..end'"
                )
            pats.append((parts[0], parts[1]))
            continue
        s = str(p).strip()
        if not s:
            continue
        if ".." in s and "..." not in s:
            parts = _region(s)
            if isinstance(parts, tuple):
                pats.append(parts)
                continue
        pats.append(s)
    if not pats:
        return []
    lbls = _find_trackable(real, with_functions=False).get("labels") or []
    funcs = None
    points = []
    for pat in pats:
        if isinstance(pat, (list, tuple)):
            b, e = str(pat[0]).strip(), str(pat[1]).strip()
            rb = _resolve_single_side(b, lbls, for_begin=True)
            re_ = _resolve_single_side(e, lbls, for_begin=False)
            if rb is None or re_ is None:
                if funcs is None:
                    funcs = (
                        _find_trackable(real, with_functions=True).get("functions")
                        or {}
                    )
                if rb is None:
                    rb = _resolve_single_side(b, lbls, funcs, for_begin=True)
                if re_ is None:
                    re_ = _resolve_single_side(e, lbls, funcs, for_begin=False)
            if rb is None or re_ is None:
                continue
            try:
                if int(re_["addr"]) <= int(rb["addr"]):
                    raise ValueError(
                        f"invalid region {b!r}..{e!r}: end does not follow begin"
                    )
            except (KeyError, TypeError, ValueError) as ex:
                if isinstance(ex, ValueError) and "does not follow" in str(ex):
                    raise
                continue
            pair = f"target{len(points)}"
            rb = {
                **rb,
                "pair": pair,
                "pair_side": "begin",
                "end": int(re_["addr"]),
            }
            re_ = {**re_, "pair": pair, "pair_side": "end"}
            points.append(rb)
            points.append(re_)
            continue
        hit_label = None
        for lb in lbls:
            if str(lb.get("name", "")) == pat:
                hit_label = lb
                break
        if hit_label is not None:
            points.append(
                {"name": pat, "addr": int(hit_label["addr"]), "kind": "label"}
            )
            continue
        hexed = _parse_hex_addr(pat)
        if hexed is not None:
            points.append({"name": pat, "addr": int(hexed), "kind": "label"})
            continue
        if funcs is None:
            funcs = _find_trackable(real, with_functions=True).get("functions") or {}
        fmatch = _match_function(pat, funcs)
        if fmatch is not None:
            start, end = funcs[fmatch]
            try:
                sym = str(_demangle_sym(str(fmatch)))
            except Exception:
                sym = str(fmatch)
            points.append(
                {
                    "name": sym,
                    "addr": int(start),
                    "end": int(end),
                    "kind": "func_entry",
                    "func": sym,
                }
            )
            points.append(
                {
                    "name": sym,
                    "addr": int(end),
                    "kind": "func_exit",
                    "func": sym,
                }
            )
    seen, uniq = set(), []
    for pt in points:
        kind = pt.get("kind")
        if kind == "func_exit":
            key = ("func_exit", str(pt.get("func", "")), str(pt.get("name", "")))
        else:
            try:
                key = ("addr", int(pt.get("addr", 0)))
            except (TypeError, ValueError):
                key = ("name", str(pt.get("name", "")))
        if key in seen:
            continue
        seen.add(key)
        uniq.append(pt)
    return uniq


def _executable_code_segments(exec_path):
    real = resolve_exec(exec_path)
    pic, angr_base = _info._pic_base(real)
    base = int(angr_base) if pic else 0
    segments = []
    with open(real, "rb") as fh:
        elffile = ELFFile(fh)
        for seg in elffile.iter_segments():
            if seg["p_type"] != "PT_LOAD" or not int(seg["p_flags"]) & 1:
                continue
            filesz = int(seg["p_filesz"])
            if filesz <= 0:
                continue
            fh.seek(int(seg["p_offset"]))
            blob = fh.read(filesz)
            if len(blob) < filesz:
                continue
            start = int(seg["p_vaddr"]) + base
            segments.append((start, start + filesz, blob))
    return segments


def _instruction_boundaries(seg_start, blob, stop_addr):
    md = _ARCH.disassembler()
    starts = set()
    seg_start = int(seg_start)
    limit = min(len(blob), max(0, int(stop_addr) - seg_start + 1))
    pos = 0
    while pos < limit:
        insns = list(md.disasm(blob[pos : limit + 15], seg_start + pos))
        for insn in insns:
            starts.add(int(insn.address))
            pos = int(insn.address) - seg_start + int(insn.size)
            if pos >= limit:
                break
        else:
            if not insns:
                pos += 1
    return starts


def _validate_track_points(exec_path, points):
    patched = [
        pt for pt in (points or []) if str(pt.get("kind", "label")) != "func_exit"
    ]
    if not patched:
        return
    segments = _executable_code_segments(exec_path)
    resolved = []
    max_addr = {}
    for pt in patched:
        name = pt.get("name", "?")
        try:
            addr = int(pt["addr"])
        except (KeyError, TypeError, ValueError) as exc:
            raise SystemExit(f"track point {name!r} has no valid address") from exc
        for idx, (lo, hi, _blob) in enumerate(segments):
            if lo <= addr < hi:
                resolved.append((name, addr, idx))
                max_addr[idx] = max(max_addr.get(idx, addr), addr)
                break
        else:
            raise SystemExit(
                f"track point {name!r} at {addr:#x} is not in executable code "
                f"of {exec_path!r}"
            )
    starts_by_seg = {
        idx: _instruction_boundaries(segments[idx][0], segments[idx][2], top)
        for idx, top in max_addr.items()
    }
    for name, addr, idx in resolved:
        if addr not in starts_by_seg[idx]:
            raise SystemExit(
                f"track point {name!r} at {addr:#x} is not an instruction "
                f"boundary in {exec_path!r}"
            )


def _validate_patch_bounds(point, link_addr, patch_len, bounds, bias=0):
    if not bounds:
        return
    name = (point or {}).get("name", "?")
    start_addr = int(link_addr)
    end_addr = start_addr + int(patch_len)
    for start, end in bounds:
        if start <= start_addr < end:
            if end_addr > end:
                raise SystemExit(
                    f"track point {name!r} at {start_addr + int(bias):#x} "
                    f"needs {int(patch_len)} byte(s) but the function ends "
                    f"at {end + int(bias):#x}; add padding after the label"
                )
            return
        if start_addr < start < end_addr:
            raise SystemExit(
                f"track point {name!r} at {start_addr + int(bias):#x} "
                f"needs {int(patch_len)} byte(s), overwriting the function "
                f"entry at {start + int(bias):#x}; add padding after the label "
                "so the detour stays clear of it"
            )


def _elf_image_end(exec_path):
    with open(exec_path, "rb") as fh:
        elffile = ELFFile(fh)
        end = 0
        for seg in elffile.iter_segments():
            if seg["p_type"] != "PT_LOAD":
                continue
            end = max(end, int(seg["p_vaddr"]) + int(seg["p_memsz"]))
    return end


def _find_cave(pid, exec_path, bias, entry, size=1 << 20):
    end = _elf_image_end(exec_path)
    base = (int(bias) + int(end) + 0xFFF) & ~0xFFF
    for step in (0, 0x100000, 0x200000, 0x400000, 0x800000, 0x1000000):
        cave = remote_mmap(pid, size, hint=base + step, anchor=entry)
        if abs(cave - base) < 2**30:
            return cave
    raise SystemExit("could not place trampoline cave within 2G of the executable")


def _init_ring_file(path, n_events, slots):
    lay = _ARCH.profile_ring_layout(len(list(n_events or [])), slots)
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.ftruncate(fd, lay["total"])
        mm = mmap.mmap(fd, lay["total"], access=mmap.ACCESS_WRITE)
        try:
            struct.pack_into(
                "<QQQQQ",
                mm,
                0,
                _ARCH._TRACK_RING_MAGIC,
                0,
                lay["capacity"],
                lay["stride"],
                len(list(n_events or [])),
            )
            mm.flush()
        finally:
            mm.close()
    finally:
        os.close(fd)
    return lay


def _dump_results(
    ring_path,
    ev_list,
    exec_path,
    cmd,
    selected,
    overhead=None,
    drop_last=False,
    open_ended=False,
):
    records = RingReader(ring_path, ev_list).records()
    if drop_last and records and not open_ended:
        records = records[:-1]
    id2m = dict(enumerate(selected))
    hits = [
        {
            "name": id2m.get(r["point_id"], {}).get("name", r["point_id"]),
            "kind": id2m.get(r["point_id"], {}).get("kind", "label"),
            "pair": id2m.get(r["point_id"], {}).get("pair"),
            "pair_side": id2m.get(r["point_id"], {}).get("pair_side"),
            "seq": int(r["seq"]),
            "address": _point_address(id2m.get(r["point_id"], {})),
            "tid": int(r.get("tid", 0)),
            **{e: int(r.get(e, 0)) for e in ev_list},
        }
        for r in records
    ]
    rows = _pair_deltas(hits, ev_list, overhead, open_ended=open_ended)
    df = _rows_to_df(rows, ev_list)
    duration_columns = [
        column
        for column in df.columns
        if isinstance(column, str)
        and (column == "duration_time" or column.startswith("duration_time:"))
    ]
    if duration_columns:
        try:
            _tsc = _info.tsc_freq()
        except Exception:
            _tsc = None
        if _tsc and _tsc > 0:
            _freq = float(_tsc)
        else:
            try:
                _freq = float(_info.cpuinfo(["freq"]).iloc[0]["freq"])
            except Exception:
                _freq = 0.0
        if _freq and _freq > 0:
            for column in duration_columns:
                try:
                    df[column] = df[column] * 1e9 / _freq
                except (TypeError, ValueError):
                    df[column] = (
                        pd.to_numeric(df[column], errors="coerce") * 1e9 / _freq
                    )
    payload_rows = df.to_dict(orient="records")
    if open_ended:
        for row in payload_rows:
            for key, value in list(row.items()):
                if isinstance(value, float) and math.isnan(value):
                    row[key] = None
    payload = _payload(
        exec_path,
        cmd,
        ev_list,
        payload_rows,
        overhead=overhead,
    )
    try:
        df["file"] = payload["file"]
    except Exception:  # pragma: no cover
        pass
    try:
        df["mode"] = payload.get("mode", "record")
    except Exception:  # pragma: no cover
        pass
    try:
        df.attrs["file"] = payload["file"]
        df.attrs["id"] = payload["id"]
        df.attrs["info"] = payload["info"]
        df.attrs["config"] = payload["config"]
        df.attrs["payload"] = payload
    except Exception:  # pragma: no cover
        pass
    return df


def _subtract_overhead(raw, overhead):
    try:
        oh = int(overhead or 0)
    except (TypeError, ValueError):
        oh = 0
    if oh <= 0:
        return int(raw) & _MASK64
    raw = int(raw) & _MASK64
    return raw - oh if raw >= oh else 0


def _warn_calibration(ex):
    print(
        f"cannot calibrate the tracking overhead: {ex}; recording overhead is "
        "reported as 0 and stays in every sample",
        file=sys.stderr,
    )


def _zero_overhead(ev_list):
    return {kind: {e: 0 for e in ev_list} for kind in _TRACK_KINDS}


def _measure_pairs(fn, ev_list, ring, stride, trials):
    base = _ARCH._TRACK_SLOT_EVENTS_OFF
    try:
        cap = int(struct.unpack_from("<Q", ring, 16)[0])
        mask = cap - 1 if cap > 0 and not (cap & (cap - 1)) else None
    except Exception:
        mask = None
    try:
        struct.pack_into("<Q", ring, _ARCH._TRACK_RING_HEAD_OFF, 0)
    except Exception:
        pass
    deltas = {e: [] for e in ev_list}
    for trial in range(max(int(trials), 1)):
        fn()
        try:
            head = struct.unpack_from("<Q", ring, _ARCH._TRACK_RING_HEAD_OFF)[0]
        except Exception:
            head = 0
        if head != 2 * (trial + 1):
            continue
        if mask is None:
            first, second = 2 * trial, 2 * trial + 1
        else:
            first, second = (head - 2) & mask, (head - 1) & mask
        for i, e in enumerate(ev_list):
            off0 = _ARCH._TRACK_RING_DATA_OFF + first * stride + base + 8 * i
            off1 = _ARCH._TRACK_RING_DATA_OFF + second * stride + base + 8 * i
            try:
                v0 = struct.unpack_from("<Q", ring, off0)[0]
                v1 = struct.unpack_from("<Q", ring, off1)[0]
            except Exception:  # pragma: no cover
                continue
            deltas[e].append((v1 - v0) & _MASK64)
    out = {}
    for e, vals in deltas.items():
        if not vals:
            out[e] = 0
            continue
        vals.sort()
        out[e] = int(vals[len(vals) // 2])
    return out


def _build_label_calibration(
    ev_list, indices, ring_addr, exec_addr, layout, tid_off=None
):
    stub_len = _ARCH._PATCH_SIZE
    stub_addr, addr1, addr_ret = exec_addr, exec_addr, exec_addr
    b0, b1 = b"", b""
    for _ in range(4):
        nb0 = _ARCH.build_profile_detour(
            0,
            ev_list,
            indices,
            ring_addr,
            exec_addr,
            stub_addr,
            layout,
            b"",
            True,
            tid_off,
        )
        nb1 = _ARCH.build_profile_detour(
            1, ev_list, indices, ring_addr, addr1, addr_ret, layout, b"", True, tid_off
        )
        nstub = exec_addr + len(nb0)
        naddr1 = (nstub + stub_len + 15) & ~15
        nret = naddr1 + len(nb1)
        b0, b1 = nb0, nb1
        if (nstub, naddr1, nret) == (stub_addr, addr1, addr_ret):
            break
        stub_addr, addr1, addr_ret = nstub, naddr1, nret
    if exec_addr + len(b0) != stub_addr or addr1 + len(b1) != addr_ret:
        raise RuntimeError("calibration layout did not converge")
    stub = _ARCH.patch_jmp(stub_addr, addr1)
    pad = addr1 - (stub_addr + stub_len)
    if pad < 0:
        raise RuntimeError("calibration layout did not converge")
    return b0 + stub + get_arch().nop_bytes(pad) + b1 + get_arch().return_stub_bytes()


def _build_func_calibration(
    ev_list, indices, ring_addr, exec_addr, layout, shadow_top, tid_off=None
):
    stub_len = _ARCH._PATCH_SIZE
    nops = get_arch().nop_bytes(stub_len)
    site_addr, resume, exit_addr = exec_addr, exec_addr, exec_addr
    entry, exit_ = b"", b""
    for _ in range(4):
        nentry = _ARCH.build_profile_func_entry_raw(
            0,
            ev_list,
            indices,
            ring_addr,
            exec_addr,
            site_addr,
            stub_len,
            nops,
            layout,
            shadow_top,
            exit_addr,
            tid_off,
        )
        nexit = _ARCH.build_profile_func_exit(
            1,
            ev_list,
            indices,
            ring_addr,
            exit_addr,
            layout,
            shadow_top=shadow_top,
            tid_off=tid_off,
        )
        nsite = exec_addr + len(nentry)
        nresume = nsite + stub_len
        nexit_addr = (nresume + 1 + 15) & ~15
        entry, exit_ = nentry, nexit
        if (nsite, nresume, nexit_addr) == (site_addr, resume, exit_addr):
            break
        site_addr, resume, exit_addr = nsite, nresume, nexit_addr
    if exec_addr + len(entry) != site_addr:
        raise RuntimeError("calibration layout did not converge")
    pad = exit_addr - (resume + 1)
    if pad < 0:
        raise RuntimeError("calibration layout did not converge")
    return (
        entry
        + nops
        + get_arch().return_stub_bytes()
        + get_arch().nop_bytes(pad)
        + exit_
    )


def _calibrate_overhead(
    ev_list,
    force_typ,
    group,
    trials=None,
    layout=None,
    tid_off=None,
):
    ev_list = list(ev_list or [])
    if not ev_list:
        return {}
    trials = _CALIBRATION_TRIALS if trials is None else max(1, int(trials))
    if layout is None:
        lay = _ARCH.profile_ring_layout(len(ev_list), 2)
    else:
        lay = dict(layout)
    stride = lay["stride"]
    total = _ARCH._TRACK_RING_DATA_OFF + 2 * max(int(trials), 1) * int(stride)
    ring = ctypes.create_string_buffer(total)
    ring_addr = ctypes.addressof(ring)
    struct.pack_into(
        "<QQQQQ",
        ring,
        0,
        _ARCH._TRACK_RING_MAGIC,
        0,
        lay["capacity"],
        lay["stride"],
        len(ev_list),
    )
    exec_size = 16384
    mm = mmap.mmap(
        -1,
        exec_size,
        prot=mmap.PROT_READ | mmap.PROT_WRITE | mmap.PROT_EXEC,
        flags=mmap.MAP_PRIVATE | mmap.MAP_ANONYMOUS,
    )
    try:
        exec_addr = ctypes.addressof(ctypes.c_char.from_buffer(mm))
    except Exception as exc:  # pragma: no cover
        mm.close()
        raise RuntimeError("cannot address executable calibration page") from exc
    shpage = None
    shadow_top = 0
    if _TRACK_KIND_FUNC in _TRACK_KINDS:
        if tid_off is None:
            shpage = mmap.mmap(-1, 0x10000, prot=mmap.PROT_READ | mmap.PROT_WRITE)
            try:
                shadow_top = ctypes.addressof(ctypes.c_char.from_buffer(shpage))
                struct.pack_into("<Q", shpage, 0, shadow_top + 8)
            except Exception:  # pragma: no cover
                shadow_top = 0
        else:
            try:
                _nstacks = int(_ARCH._SHADOW_NSTACKS)
                _depth = int(_ARCH._SHADOW_DEPTH)
            except Exception:  # pragma: no cover
                _nstacks, _depth = 64, 1024
            _tops_size = _nstacks * 8
            _stacks_size = _nstacks * _depth * 8
            _total = _tops_size + _stacks_size
            _total = ((_total + 0xFFF) & ~0xFFF) or 0x1000
            shpage = mmap.mmap(-1, _total, prot=mmap.PROT_READ | mmap.PROT_WRITE)
            try:
                shadow_top = ctypes.addressof(ctypes.c_char.from_buffer(shpage))
                _data_base = shadow_top + _tops_size
                for _i in range(_nstacks):
                    _top = _data_base + _i * _depth * 8
                    struct.pack_into("<Q", shpage, _i * 8, _top)
            except Exception:  # pragma: no cover
                shadow_top = 0
    counters, fresh_indices = open_counters(ev_list, force_typ, group, pid=0)
    try:
        out = {}
        for kind in _TRACK_KINDS:
            if kind == _TRACK_KIND_FUNC and not shadow_top:
                out[kind] = {e: 0 for e in ev_list}
                continue
            if kind == _TRACK_KIND_LABEL:
                blob = _build_label_calibration(
                    ev_list, fresh_indices, ring_addr, exec_addr, lay, tid_off
                )
            else:
                blob = _build_func_calibration(
                    ev_list,
                    fresh_indices,
                    ring_addr,
                    exec_addr,
                    lay,
                    shadow_top,
                    tid_off,
                )
            if len(blob) > exec_size:
                raise RuntimeError("calibration blob does not fit the exec page")
            mm.seek(0)
            mm.write(blob)
            try:
                mm.flush()
            except Exception:  # pragma: no cover
                pass
            fn = ctypes.CFUNCTYPE(None)(exec_addr)
            out[kind] = _measure_pairs(fn, ev_list, ring, stride, trials)
    finally:
        for c in counters:
            try:
                try:
                    c.disable()
                finally:
                    c.close()
            except Exception:  # pragma: no cover
                pass
        try:
            mm.close()
        except Exception:
            pass
        if shpage is not None:
            try:
                shpage.close()
            except Exception:
                pass
    return out


def _pair_deltas(hits, ev_list, overhead=None, open_ended=False):
    ev_list = list(ev_list or [])
    overhead = overhead or {}
    ordered_all = sorted(hits or [], key=lambda h: int(h.get("seq", 0)))

    def _is_func(h):
        return h.get("kind") in ("func_entry", "func_exit")

    def _kind_of(h):
        return "func" if _is_func(h) else "label"

    def _is_suffix(h):
        n = h.get("name")
        return isinstance(n, str) and (n.endswith("_begin") or n.endswith("_end"))

    explicit = [h for h in ordered_all if h.get("pair")]
    ordered = [h for h in ordered_all if not h.get("pair")]
    func_hits = [h for h in ordered if _is_func(h)]
    suffix_hits = [h for h in ordered if not _is_func(h) and _is_suffix(h)]
    plain_hits = [h for h in ordered if not _is_func(h) and not _is_suffix(h)]

    def _delta(b, h, e):
        raw = (int(h.get(e, 0)) - int(b.get(e, 0))) & _MASK64
        return _subtract_overhead(raw, (overhead.get(_kind_of(b)) or {}).get(e, 0))

    def _row(rname, iteration, b, h):
        row = {
            "name": rname,
            "iteration": iteration,
            "operations": 1,
            **{e: _delta(b, h, e) for e in ev_list},
        }
        if b.get("address") is not None:
            row["address"] = b.get("address")
        try:
            btid = int(b.get("tid", 0))
            htid = int(h.get("tid", 0))
        except (TypeError, ValueError):
            btid = htid = 0
        if btid or htid:
            row["tid"] = btid
        return row

    def _open_row(rname, iteration, b):
        row = {
            "name": rname,
            "iteration": iteration,
            "operations": 1,
            **{e: None for e in ev_list},
        }
        if b.get("address") is not None:
            row["address"] = b.get("address")
        try:
            btid = int(b.get("tid", 0))
        except (TypeError, ValueError):  # pragma: no cover
            btid = 0
        if btid:
            row["tid"] = btid
        return row

    rows = []

    if explicit:
        end_names = {
            hit.get("pair"): hit.get("name")
            for hit in explicit
            if hit.get("pair_side") == "end"
        }
        grouped = {}
        for hit in explicit:
            try:
                htid = int(hit.get("tid", 0))
            except (TypeError, ValueError):  # pragma: no cover
                htid = 0
            grouped.setdefault((hit.get("pair"), htid), []).append(hit)
        counts = {}
        for (pair, htid), group in grouped.items():
            stack = []
            for hit in group:
                if hit.get("pair_side") == "begin":
                    stack.append(hit)
                elif hit.get("pair_side") == "end" and stack:
                    begin = stack.pop()
                    rname = f"{begin.get('name')}..{hit.get('name')}"
                    idx = counts.get((rname, htid), 0)
                    counts[(rname, htid)] = idx + 1
                    rows.append(_row(rname, idx, begin, hit))
            if open_ended:
                for begin in stack:
                    end_name = end_names.get(pair) or ""
                    rname = (
                        f"{begin.get('name')}..{end_name}"
                        if end_name
                        else str(begin.get("name"))
                    )
                    idx = counts.get((rname, htid), 0)
                    counts[(rname, htid)] = idx + 1
                    rows.append(_open_row(rname, idx, begin))

    if not func_hits and not suffix_hits and not plain_hits:
        return rows

    if plain_hits:
        idx = 0
        used = set()
        grouped_plain = {}
        for i, hit in enumerate(plain_hits):
            try:
                htid = int(hit.get("tid", 0))
            except (TypeError, ValueError):
                htid = 0
            grouped_plain.setdefault(htid, []).append((i, hit))
        for items in grouped_plain.values():
            j = 0
            while j + 1 < len(items):
                i, b = items[j]
                _, h = items[j + 1]
                rows.append(_row(f"{b.get('name')}..{h.get('name')}", idx, b, h))
                used.add(i)
                used.add(items[j + 1][0])
                idx += 1
                j += 2
        if open_ended:
            open_counts = {}
            for i, hit in enumerate(plain_hits):
                if i in used:
                    continue
                name = str(hit.get("name"))
                try:
                    htid = int(hit.get("tid", 0))
                except (TypeError, ValueError):  # pragma: no cover
                    htid = 0
                key = (name, htid)
                at = open_counts.get(key, 0)
                open_counts[key] = at + 1
                rows.append(_open_row(name, at, hit))

    if func_hits:
        pending, counts = {}, {}
        for h in func_hits:
            sym = h.get("name")
            if not isinstance(sym, str):
                continue
            try:
                htid = int(h.get("tid", 0))
            except (TypeError, ValueError):  # pragma: no cover
                htid = 0
            key = (sym, htid)
            if h.get("kind") == "func_entry":
                pending.setdefault(key, []).append(h)
                continue
            stack = pending.get(key)
            if not stack:
                continue
            b = stack.pop()
            idx = counts.get(key, 0)
            counts[key] = idx + 1
            rows.append(_row(sym, idx, b, h))
        if open_ended:
            for (sym, htid), stack in pending.items():
                for b in stack:
                    idx = counts.get((sym, htid), 0)
                    counts[(sym, htid)] = idx + 1
                    rows.append(_open_row(sym, idx, b))

    if suffix_hits:
        pending, counts = {}, {}
        for h in suffix_hits:
            n = h.get("name")
            try:
                htid = int(h.get("tid", 0))
            except (TypeError, ValueError):  # pragma: no cover
                htid = 0
            if n.endswith("_begin"):
                pending.setdefault((n[: -len("_begin")], htid), []).append(h)
            elif n.endswith("_end"):
                base = n[: -len("_end")]
                stack = pending.get((base, htid))
                if not stack:
                    continue
                b = stack.pop()
                rname = f"{base}_begin..{base}_end"
                idx = counts.get((rname, htid), 0)
                counts[(rname, htid)] = idx + 1
                rows.append(_row(rname, idx, b, h))
        if open_ended:
            for (base, htid), stack in pending.items():
                for b in stack:
                    rname = f"{base}_begin..{base}_end"
                    idx = counts.get((rname, htid), 0)
                    counts[(rname, htid)] = idx + 1
                    rows.append(_open_row(rname, idx, b))

    return rows


def _point_address(point):
    try:
        return int((point or {}).get("addr"))
    except (TypeError, ValueError):
        return None


def _rows_to_df(rows, ev_list):
    columns = ["name", "iteration", "operations", *list(ev_list or [])]
    if any(isinstance(r, dict) and r.get("address") is not None for r in rows or []):
        columns.append("address")
    if any(isinstance(r, dict) and r.get("tid") for r in rows or []):
        columns.append("tid")
    df = pd.DataFrame(rows, columns=columns)
    try:
        tids = pd.to_numeric(df.get("tid"), errors="coerce")
        tids = tids.dropna()
        if len(tids):
            df["threads"] = 1
    except Exception:
        pass
    return df


def _payload(exec_path, cmd, event, output, overhead=None):
    asked = str(cmd[0]) if cmd else str(exec_path)
    try:
        base = os.path.basename(asked)
    except Exception:  # pragma: no cover
        base = "track"
    sha = None
    try:
        sha = _content_hash8(str(exec_path))
    except Exception:
        sha = None
    file_label = f"{base}@{sha}" if sha else base
    binary_id = {"path": base, "sha": sha} if sha else {"path": base}
    events = list(event or [])
    event_labels = [str(e) for e in events]
    config = {"events": ",".join(event_labels)}
    try:
        if overhead is not None:
            config["overhead"] = {
                k: {
                    label: int((overhead.get(k) or {}).get(e, 0))
                    for e, label in zip(events, event_labels)
                }
                for k in (overhead or {})
            }
    except Exception:  # pragma: no cover
        pass
    run_id = None
    try:
        run_id = _id_hash(None, config, binary_id)
    except Exception:
        run_id = None
    names = sorted({r.get("name") for r in (output or []) if r.get("name")})
    if len(names) == 1:
        top_name = f"{names[0]}-{run_id}" if run_id else names[0]
    else:
        top_name = f"track-{run_id}" if run_id else "track"
    try:
        cpu = _info.cpuinfo(list(_info._CPUINFO_FIELDS)).iloc[0].to_dict()
    except Exception:
        cpu = {}
    try:
        host = _info.hostname()
    except Exception:
        host = None
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    return {
        "file": file_label,
        "name": top_name,
        "id": run_id,
        "time": now,
        "mode": "record",
        "info": {"cpu": cpu, "hostname": host},
        "config": config,
        "output": list(output or []),
    }


def _interrupt_handler(signum, _frame):
    raise KeyboardInterrupt(f"received signal {signum}")
