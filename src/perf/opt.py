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

import bisect
import copy
import math
import os
import shutil
import struct
import sys

import pandas as pd
from elftools.elf.elffile import ELFFile

from . import data as _data, info as _info
from .arch import arch as get_arch
from .cfg import _deep_merge
from .core import demangle
from .data import loads_json, strip_run_id as _strip_run_id
from .exec import _relr_relocations, resolve_exec
from .mca import _DEFAULT_EXPLORE as _MCA_DEFAULT_EXPLORE, _VALID_EXPLORE_KEYS
from .util import begin_stage, end_stage, set_label, with_progress

__all__ = [
    "collect_hotness",
    "default_output",
    "describe",
    "discover_functions",
    "merge_config",
    "optimize",
    "plan",
    "report_json",
]

_PASSES = ("peephole", "branch", "layout", "align")
_DEFAULT_EXPLORE = {**_MCA_DEFAULT_EXPLORE, "timeout": 2.0}
_DEFAULT_OPTIMIZE = {
    "opt": list(_PASSES),
    "layout": {"align": 16, "order": "hot-first"},
    "explore": dict(_DEFAULT_EXPLORE),
}
_VALID_OPTIMIZE_KEYS = frozenset(_DEFAULT_OPTIMIZE)
_VALID_LAYOUT_KEYS = frozenset({"align", "order"})
_ORDERS = ("hot-first", "as-is")


def default_output(path):
    file = str(path)
    directory, name = os.path.split(file)
    stem, ext = os.path.splitext(name)
    if not stem:
        stem, ext = name, ""
    out = f"{stem}.opt{ext}"
    return os.path.join(directory, out) if directory else out


def discover_functions(path):
    text = _text_section(path)
    lo, hi = text["addr"], text["addr"] + text["size"]
    symtab_found = _symtab_functions(path)
    found = dict(symtab_found)
    if not symtab_found or not _has_symtab(path):
        discovered = _angr_functions(path)
        if discovered:
            merged = dict(discovered)
            merged.update(symtab_found)
            found = merged

    cands = []
    for name, (start, end) in found.items():
        try:
            s, e = int(start), int(end)
        except Exception:
            continue
        if s < lo or s >= hi:
            continue
        if e < s or e > hi:
            e = s
        cands.append((str(name), s, e))

    cands.sort(key=lambda item: (item[1], item[2], item[0]))
    out = {}
    for idx, (name, s, e) in enumerate(cands):
        if e <= s:
            nxt = cands[idx + 1][1] if idx + 1 < len(cands) else hi
            e = min(max(nxt, s + 1), hi)
        if e <= s or s < lo or e > hi:
            continue
        out.setdefault(name, (s, e))

    seen = {}
    deduped = {}
    for name, bounds in sorted(out.items(), key=lambda kv: (kv[1], kv[0])):
        if bounds in seen:
            continue
        seen[bounds] = name
        deduped[name] = bounds
    disjoint = {}
    covered_end = lo
    for name, (start, end) in sorted(
        deduped.items(), key=lambda kv: (kv[1][0], -(kv[1][1] - kv[1][0]), kv[0])
    ):
        if start < covered_end:
            continue
        disjoint[name] = (start, end)
        covered_end = end
    return disjoint


def collect_hotness(paths):
    if paths is None:
        return {}, {}
    if isinstance(paths, (str, os.PathLike, pd.DataFrame)):
        paths = [paths]
    raw_sources = []
    seen = set()
    seen_frames = set()

    def _claim(path):
        try:
            real = os.path.realpath(path)
        except OSError:
            real = path
        if real in seen:
            return False
        seen.add(real)
        return True

    for entry in list(paths):
        if isinstance(entry, pd.DataFrame):
            if id(entry) in seen_frames:
                continue
            seen_frames.add(id(entry))
            scores = _hotness_from_dataframe(entry)
            if scores:
                raw_sources.append((scores, "<dataframe>"))
            continue
        path = str(entry)
        if not _claim(path):
            continue
        if os.path.isdir(path):
            for root, _dirs, files in os.walk(path):
                for name in sorted(files):
                    full = os.path.join(root, name)
                    if not _claim(full):
                        continue
                    if name.endswith(".json"):
                        try:
                            scores = _hotness_from_json_file(full)
                        except Exception:
                            continue
                        if scores:
                            raw_sources.append((scores, full))
                    else:
                        try:
                            if _data.is_record(full):
                                scores = _hotness_from_perf_data(full)
                                if scores:
                                    raw_sources.append((scores, full))
                        except Exception:
                            continue
            continue
        if not os.path.isfile(path):
            print(
                f"warning: data path {path!r} does not exist; skipping", file=sys.stderr
            )
            continue
        if path.endswith(".json"):
            try:
                scores = _hotness_from_json_file(path)
            except Exception as ex:  # pragma: no cover
                print(
                    f"warning: cannot parse {path!r}: {ex}; skipping", file=sys.stderr
                )
                continue
            if scores:
                raw_sources.append((scores, path))
            continue
        try:
            if _data.is_record(path):
                scores = _hotness_from_perf_data(path)
                if scores:
                    raw_sources.append((scores, path))
                continue
        except Exception:
            pass

        try:
            payload = _load_json_envelope(path)
            scores = _hotness_from_envelope(payload)
            if scores:
                raw_sources.append((scores, path))
        except Exception:  # pragma: no cover
            print(f"warning: unsupported data file {path!r}; skipping", file=sys.stderr)
            continue

    combined = {}
    details = {}
    for scores, origin in raw_sources:
        peak_f = 0.0
        for value in scores.values():
            try:
                current = float(value)
            except (TypeError, ValueError, OverflowError):
                continue
            if current != current or not math.isfinite(current) or current <= 0:
                continue
            peak_f = max(peak_f, current)
        if peak_f <= 0:
            continue
        for name, value in scores.items():
            try:
                norm = float(value) / peak_f
            except (TypeError, ValueError, OverflowError):
                continue
            if norm != norm:
                continue
            if not math.isfinite(norm) or norm < 0:
                continue
            combined[name] = combined.get(name, 0.0) + norm
            try:
                details.setdefault(name, []).append((origin, float(value)))
            except (TypeError, ValueError, OverflowError):
                continue
    return combined, details


def merge_config(config=None):
    base = copy.deepcopy(_DEFAULT_OPTIMIZE)
    if config is None:
        merged = base
    elif isinstance(config, dict):
        merged = _deep_merge(base, dict(config))
    else:
        raise ValueError(f"config must be a dict, got {config!r}")

    layout = merged.get("layout")
    if not isinstance(layout, dict):
        raise ValueError(f"layout config must be a dict, got {layout!r}")
    explore = merged.get("explore")
    if explore is not None and not isinstance(explore, dict):
        raise ValueError(
            f"unknown explore config {explore!r}; expected a dict like "
            f"{_DEFAULT_EXPLORE!r}"
        )
    for key in merged:
        if key not in _VALID_OPTIMIZE_KEYS:
            raise ValueError(
                f"unknown config key {key!r}; expected one of "
                f"{', '.join(sorted(_VALID_OPTIMIZE_KEYS))}"
            )
    for key in layout:
        if key not in _VALID_LAYOUT_KEYS:
            raise ValueError(
                f"unknown layout config key {key!r}; expected one of "
                f"{', '.join(sorted(_VALID_LAYOUT_KEYS))}"
            )
    if explore is not None:
        for key in explore:
            if key not in _VALID_EXPLORE_KEYS:
                raise ValueError(
                    f"unknown explore key {key!r}; expected one of "
                    f"{', '.join(sorted(_VALID_EXPLORE_KEYS))}"
                )
        for key in (
            "steps",
            "states",
            "branches",
            "projects_max",
            "explore_cache_max",
            "solve_cache_max",
            "static_table_cache_max",
        ):
            value = explore.get(key)
            if value is not None:
                if isinstance(value, (list, tuple)):
                    raise ValueError(
                        f"explore.{key} must be a single integer >= 1, got {value!r}"
                    )
                try:
                    if isinstance(value, bool):
                        raise TypeError
                    number = int(value, 0) if isinstance(value, str) else int(value)
                except (TypeError, ValueError) as ex:
                    raise ValueError(
                        f"explore.{key} must be an integer >= 1, got {value!r}"
                    ) from ex
                if number < 1:
                    raise ValueError(f"explore.{key} must be >= 1, got {value!r}")
        timeout = explore.get("timeout")
        if timeout is not None:
            if isinstance(timeout, (list, tuple)):
                raise ValueError(
                    f"explore.timeout must be a single value > 0, got {timeout!r}"
                )
            try:
                if isinstance(timeout, bool):
                    raise TypeError
                number = float(timeout)
            except (TypeError, ValueError) as ex:
                raise ValueError(
                    f"explore.timeout must be > 0, got {timeout!r}"
                ) from ex
            if not number > 0:
                raise ValueError(f"explore.timeout must be > 0, got {timeout!r}")

    opt = _parse_opt(merged.get("opt"))
    align = layout.get("align", 16)
    try:
        if isinstance(align, bool):
            raise TypeError
        if isinstance(align, float):
            if not align.is_integer():
                raise TypeError
            align = int(align)
        else:
            align = int(align)
    except (TypeError, ValueError, OverflowError) as ex:
        raise ValueError(f"align must be an integer, got {align!r}") from ex
    if align < 1 or align > 4096 or align & (align - 1):
        raise ValueError(
            f"align must be a power of two between 1 and 4096, got {align!r}"
        )
    order = layout.get("order", "hot-first")
    if order not in _ORDERS:
        raise ValueError(f"order must be 'hot-first' or 'as-is', got {order!r}")
    explore_cfg = dict(_DEFAULT_EXPLORE)
    if isinstance(explore, dict):
        explore_cfg.update(explore)
    return {
        "opt": opt,
        "layout": {"align": align, "order": order},
        "explore": explore_cfg,
    }


def plan(config=None, opt=None):
    merged = merge_config(config)
    if opt is not None:
        merged = {**merged, "opt": _parse_opt(opt)}
    selected = list(merged["opt"])
    if "align" in selected and "layout" not in selected:
        selected = [*selected, "layout"]
    ordered = [p for p in _PASSES if p in selected]
    return ordered, merged["layout"]["align"], merged["layout"]["order"]


@with_progress(None, "optimizing")
def optimize(
    exec=None,
    output=None,
    data=None,
    opt=None,
    config=None,
    dry_run=False,
    quiet=False,
):
    merged_cfg = merge_config(config)
    selected, align, order = plan(config, opt)
    explore_cfg = dict(merged_cfg.get("explore") or {})

    if exec is None:
        raise ValueError("an input binary is required, e.g. 'a.out'")
    if isinstance(exec, (list, tuple)):
        raise ValueError("exec must be a binary path, e.g. 'a.out'")
    file = str(exec).strip()
    if not file:
        raise ValueError("an input binary is required, e.g. 'a.out'")
    if not os.path.isfile(file):
        raise ValueError(f"file {file!r} does not exist")
    real = resolve_exec(file)
    if output is None:
        requested = ""
    else:
        requested = str(output).strip()
        if not requested:
            raise ValueError("output path must not be empty")
    out_path = requested or default_output(file)
    if not dry_run and (_same_file(real, out_path) or _same_file(file, out_path)):
        raise ValueError("input and output must be different files")
    _validate_arch(real)
    data_paths = _data_sources(data)
    if not data_paths:
        raise ValueError(
            "profiling data is required (non-empty); pass DATA after '--' or "
            "data=[...] (benchmark/profile/analyze JSON, a DataFrame, or perf.data)"
        )
    set_label(str(file))
    begin_stage("collect")
    scores, _details = collect_hotness(data_paths)
    if not scores:
        raise ValueError(
            "no usable profiling data found; pass benchmark/profile/analyze "
            "JSON, a pandas DataFrame, or perf.data after '--'"
        )
    end_stage()
    begin_stage("discover")
    pie = _is_pie_elf(real)
    text_sec = _text_section(real)
    text_lo = text_sec["addr"]
    with open(real, "rb") as fh:
        original_image = fh.read()
    text_bytes = original_image[
        text_sec["offset"] : text_sec["offset"] + text_sec["size"]
    ]
    all_funcs = discover_functions(real)
    if not all_funcs:
        raise ValueError(f"no functions found in {file!r}")
    funcs = all_funcs

    blobs = {}
    for name, (start, end) in all_funcs.items():
        lo = start - text_lo
        blobs[name] = bytes(text_bytes[lo : lo + (end - start)])
    original_blobs = dict(blobs)
    peephole_stats = {
        "mov_self": 0,
        "movabs": 0,
        "nop_norm": 0,
        "lea_self": 0,
        "xchg_self": 0,
        "shift_zero": 0,
        "push_pop": 0,
    }
    branch_stats = {
        "jmp_next": 0,
        "jcc_next": 0,
        "jmp_fold": 0,
        "jcc_fold": 0,
        "jcc_invert": 0,
    }
    proof_stats = {"checked": 0, "proven": 0, "failed": 0, "skipped": 0}

    def _apply_verified(name, before, after):
        if before == after:
            return after
        proof_stats["checked"] += 1
        result = _prove_rewrite(
            before, after, all_funcs[name][0], config={"explore": explore_cfg}
        )
        if result is None:
            proof_stats["skipped"] += 1
        elif bool(result):
            proof_stats["proven"] += 1
            return after
        else:
            proof_stats["failed"] += 1
        return before

    protected = (
        _branch_targets(all_funcs, blobs)
        if "peephole" in selected or "branch" in selected
        else set()
    )
    end_stage()
    if "peephole" in selected:
        begin_stage("peephole")
        for name, (start, _end) in funcs.items():
            before = blobs[name]
            new_blob, stats = _peephole_function(before, start, protected=protected)
            blobs[name] = _apply_verified(name, before, new_blob)
            for key, value in stats.items():
                peephole_stats[key] = peephole_stats.get(key, 0) + value
        end_stage()
    if "branch" in selected:
        begin_stage("branch")
        for name, (start, _end) in funcs.items():
            before = blobs[name]
            new_blob, stats = _branch_function(before, start, protected=protected)
            blobs[name] = _apply_verified(name, before, new_blob)
            for key, value in stats.items():
                branch_stats[key] = branch_stats.get(key, 0) + value
        end_stage()

    safe_blobs = dict(blobs)
    layout_applied = False
    layout_skipped = ""
    new_layout = None
    if "layout" in selected or "align" in selected:
        begin_stage("layout")
        if not pie:
            layout_skipped = "non-PIE binaries keep their layout (safe fallback)"
        elif _has_exception_tables(real):
            layout_skipped = "exception tables keep the original layout (safe fallback)"
        elif _has_fallthrough(all_funcs, blobs):
            layout_skipped = (
                "functions fall through to the next function; "
                "layout keeps the original order (safe fallback)"
            )
        elif (
            _text_coverage(
                all_funcs,
                text_lo,
                text_lo + text_sec["size"],
                text=text_bytes,
            )
            < 1.0
        ):
            layout_skipped = (
                "function discovery does not cover all of .text; "
                "layout keeps the original order (safe fallback)"
            )
        else:
            movable = {}
            pinned = {}
            pinned_abs = {}
            text_hi = text_lo + text_sec["size"]
            for name, (start, end) in all_funcs.items():
                if _has_jump_table(blobs[name], start):
                    pinned[name] = (start, end)
                elif _layout_hazard(blobs[name], start, text_lo, text_hi):
                    pinned_abs[name] = (start, end)
                else:
                    movable[name] = (start, end)
            if order == "hot-first":
                ordered = sorted(
                    movable,
                    key=lambda n: (
                        -float(_match_hotness(n, scores)),
                        movable[n][0],
                    ),
                )
            else:
                ordered = sorted(movable, key=lambda n: movable[n][0])
            hot_align = int(align)

            branch_targets = _branch_targets(all_funcs, blobs)
            stripped = {}
            for name in ordered:
                blob, _pad = _strip_trailing_nops(blobs[name])
                if blob:
                    start, _end = all_funcs[name]
                    keep_from = start + len(blob)
                    stop = start + len(blobs[name])
                    if any(keep_from <= int(t) < stop for t in branch_targets):
                        blob = blobs[name]
                stripped[name] = blob if blob else blobs[name]

            cursor = text_lo

            if pinned or pinned_abs:
                reasons = []
                if pinned:
                    reasons.append(f"{len(pinned)} function(s) use indirect jumps")
                if pinned_abs:
                    reasons.append(
                        f"{len(pinned_abs)} function(s) use absolute addresses in .text"
                    )
                layout_skipped = (
                    f"{'; '.join(reasons)}; "
                    "layout keeps the original order (safe fallback)"
                )
            else:
                trial = {}
                cold_align = hot_align if "align" in selected else 1
                for name in ordered:
                    hot = float(_match_hotness(name, scores)) > 0
                    need = hot_align if hot else cold_align
                    cursor = (cursor + need - 1) & ~(need - 1)
                    trial[name] = cursor
                    cursor += len(stripped[name])
                if cursor - text_lo > text_sec["size"]:
                    layout_skipped = (
                        "aligned layout does not fit .text; "
                        "keeping the original order (safe fallback)"
                    )
                else:
                    new_layout = trial
                    for name, blob in stripped.items():
                        blobs[name] = blob
                    layout_applied = True
        end_stage()

    begin_stage("verify")

    def _identity_text():
        text = bytearray(text_bytes)
        mapping = {}
        for name, (start, end) in all_funcs.items():
            foff = start - text_lo
            blob = blobs[name]
            if len(blob) != end - start:
                raise ValueError(
                    f"peephole/branch changed size of {name!r}; "
                    "refusing to rewrite (safe fallback)"
                )
            text[foff : foff + (end - start)] = blob
            mapping[(start, end)] = (start, start + len(blob))
        return text, mapping

    def _layout_text():
        text = bytearray(b"\xcc" * len(text_bytes))
        mapping = {}
        for name in sorted(new_layout, key=lambda n: new_layout[n]):
            start = new_layout[name]
            off = start - text_lo
            blob = blobs[name]
            text[off : off + len(blob)] = blob
            old_lo, old_hi = all_funcs[name]
            mapping[(old_lo, old_hi)] = (start, start + len(blob))
        return text, mapping

    def _final_image(text, apply_layout, fixups):
        if apply_layout:
            new_image = _fixup_layout_image(
                real,
                original_image,
                text_sec,
                text_lo,
                all_funcs,
                blobs,
                old_to_new,
                fixups,
            )
            return bytes(new_image)
        return (
            original_image[: text_sec["offset"]]
            + bytes(text)
            + original_image[text_sec["offset"] + text_sec["size"] :]
        )

    fixup_stats = {
        "rel32": 0,
        "rip": 0,
        "rela": 0,
        "relr": 0,
        "eh_frame": 0,
        "eh_frame_hdr": 0,
    }

    def _verified(image, text, mapping):
        if bytes(text) == bytes(text_bytes) and not proof_stats["failed"]:
            return True
        try:
            _verify_text(
                image[text_sec["offset"] : text_sec["offset"] + text_sec["size"]],
                text_lo,
                mapping,
            )
            return True
        except Exception:
            return False

    def _restore_original():
        nonlocal blobs, new_text, old_to_new, final_image, fixup_stats
        nonlocal peephole_stats, branch_stats
        blobs = dict(original_blobs)
        new_text, old_to_new = _identity_text()
        fixup_stats = dict.fromkeys(fixup_stats, 0)
        peephole_stats = dict.fromkeys(peephole_stats, 0)
        branch_stats = dict.fromkeys(branch_stats, 0)
        return original_image

    if layout_applied and new_layout is not None:
        try:
            new_text, old_to_new = _layout_text()
            final_image = _final_image(new_text, True, fixup_stats)
            if not _verified(final_image, new_text, old_to_new):
                raise ValueError("optimized .text failed verification")
        except Exception as ex:
            layout_applied = False
            new_layout = None
            blobs = dict(safe_blobs)
            fixup_stats = dict.fromkeys(fixup_stats, 0)
            detail = str(ex).strip() or type(ex).__name__
            layout_skipped = (
                f"layout fixups failed ({detail}); "
                "keeping the original order (safe fallback)"
            )
            new_text, old_to_new = _identity_text()
            final_image = _final_image(new_text, False, fixup_stats)
            if not _verified(final_image, new_text, old_to_new):
                final_image = _restore_original()
    else:
        new_text, old_to_new = _identity_text()
        final_image = _final_image(new_text, False, fixup_stats)
        if not _verified(final_image, new_text, old_to_new):
            final_image = _restore_original()

    out_rows = []
    for name, (start, end) in sorted(funcs.items(), key=lambda kv: kv[1]):
        new_start = old_to_new.get((start, end), (start, end))[0]
        out_rows.append(
            {
                "name": name,
                "address": start,
                "new_address": new_start,
                "size": end - start,
                "new_size": len(blobs[name]),
                "hotness": float(_match_hotness(name, scores)),
                "moved": bool(layout_applied) and new_start != start,
            }
        )
    result = pd.DataFrame(
        out_rows,
        columns=[
            "name",
            "address",
            "new_address",
            "size",
            "new_size",
            "hotness",
            "moved",
        ],
    )
    result.attrs["opt"] = list(selected)
    result.attrs["peephole"] = dict(peephole_stats)
    result.attrs["branch"] = dict(branch_stats)
    result.attrs["proof"] = dict(proof_stats)
    result.attrs["fixups"] = dict(fixup_stats)
    result.attrs["layout"] = bool(layout_applied)
    result.attrs["layout_skipped"] = str(layout_skipped)
    result.attrs["file"] = str(file)
    result.attrs["output"] = out_path
    end_stage()
    if dry_run:
        return result

    begin_stage("write")
    out_parent = os.path.dirname(os.path.abspath(out_path))
    if out_parent:
        os.makedirs(out_parent, exist_ok=True)
    with open(out_path, "wb") as fh:
        fh.write(final_image)
    try:
        shutil.copymode(real, out_path)
    except OSError:
        pass
    try:
        mode = os.stat(out_path).st_mode
        os.chmod(out_path, mode | 0o111)
    except OSError:
        pass
    end_stage()
    return result


def report_json(df):
    try:
        records = df.to_dict(orient="records")
    except Exception:
        records = []
    attrs = dict(getattr(df, "attrs", {}) or {})
    return {
        "file": attrs.get("file", ""),
        "output": attrs.get("output", ""),
        "opt": attrs.get("opt", []),
        "peephole": attrs.get("peephole", {}),
        "branch": attrs.get("branch", {}),
        "proof": attrs.get("proof", {}),
        "fixups": attrs.get("fixups", {}),
        "layout": bool(attrs.get("layout", False)),
        "layout_skipped": attrs.get("layout_skipped", ""),
        "functions": records,
    }


def describe(plan_result):
    lines = []
    try:
        selected = plan_result.attrs.get("opt", [])
        lines.append(f"opt: {', '.join(selected)}")
    except Exception:
        pass
    try:
        records = plan_result.to_dict(orient="records")
    except Exception:
        records = []
    for row in records:
        try:
            moved = "moved" if row.get("moved") else "kept"
            lines.append(
                f"{row.get('name')} 0x{int(row.get('address')):x}->"
                f"0x{int(row.get('new_address')):x} "
                f"size {int(row.get('size'))} {moved} "
                f"hotness {float(row.get('hotness')):.3f}"
            )
        except Exception:
            continue
    return "\n".join(lines)


def _same_file(left, right):
    try:
        if os.path.realpath(os.path.abspath(left)) == os.path.realpath(
            os.path.abspath(right)
        ):
            return True
    except Exception:
        pass
    try:
        return os.path.samefile(left, right)
    except (OSError, ValueError):
        return False


def _parse_opt(value):
    if value is None:
        return list(_PASSES)
    if isinstance(value, str):
        selected = [p.strip() for p in value.split(",") if p.strip()]
    elif isinstance(value, (list, tuple)):
        selected = []
        for item in value:
            selected.extend([p.strip() for p in str(item).split(",") if p.strip()])
    else:
        raise ValueError(
            f"opt must be a comma-separated string or a list, got {value!r}"
        )
    unknown = [p for p in selected if p not in _PASSES]
    if unknown:
        raise ValueError(
            f"unknown opt pass(es) {', '.join(unknown)}; "
            f"expected one of {', '.join(_PASSES)}"
        )
    return selected


def _validate_arch(path):
    try:
        with open(path, "rb") as fh:
            elf = ELFFile(fh)
            header = elf.header
            machine = str(header["e_machine"])
            elf_class = str(header["e_ident"]["EI_CLASS"])
    except Exception:
        return
    if machine != "EM_X86_64" or elf_class != "ELFCLASS64":
        raise ValueError(
            f"unsupported ELF architecture {machine}/{elf_class} in {path!r}; "
            "perf optimize supports 64-bit x86-64 ELF binaries only"
        )


def _is_pie_elf(path):
    try:
        with open(path, "rb") as fh:
            return ELFFile(fh).header["e_type"] == "ET_DYN"
    except Exception:
        return False


def _has_exception_tables(path):
    try:
        with open(path, "rb") as fh:
            elffile = ELFFile(fh)
            sec = elffile.get_section_by_name(".gcc_except_table")
            return sec is not None and int(sec.header["sh_size"]) > 0
    except Exception:
        return True


def _text_section(path):
    try:
        with open(path, "rb") as fh:
            elffile = ELFFile(fh)
            sec = elffile.get_section_by_name(".text")
    except ValueError:
        raise
    except Exception as ex:
        raise ValueError(f"not an ELF binary: {path!r} ({ex})") from ex
    if sec is None:
        raise ValueError(f"no .text section in {path!r}")
    return {
        "addr": int(sec.header["sh_addr"]),
        "offset": int(sec.header["sh_offset"]),
        "size": int(sec.header["sh_size"]),
    }


def _symtab_functions(path):
    found = {}
    with open(path, "rb") as fh:
        elffile = ELFFile(fh)
        for sec_name in (".symtab", ".dynsym"):
            sec = elffile.get_section_by_name(sec_name)
            if sec is None:
                continue
            for sym in sec.iter_symbols():
                try:
                    typ = sym.entry["st_info"]["type"]
                    shndx = sym.entry["st_shndx"]
                    size = int(sym.entry["st_size"] or 0)
                    value = int(sym.entry["st_value"])
                    name = sym.name
                except Exception:
                    continue
                if str(typ) not in ("STT_FUNC", "STT_GNU_IFUNC", "STT_LOOS"):
                    continue
                if shndx in ("SHN_UNDEF", 0, "SHN_ABS", "SHN_COMMON"):
                    continue
                if not name:
                    continue
                bounds = (value, value + max(int(size), 0))
                if name in found:
                    if found[name] == bounds:
                        continue
                    unique = f"{name}#{value:x}"
                    while unique in found:
                        unique += "_"
                    found[unique] = bounds
                    continue
                found[name] = bounds
    return found


def _has_symtab(path):
    try:
        with open(path, "rb") as fh:
            return ELFFile(fh).get_section_by_name(".symtab") is not None
    except Exception:
        return False


def _angr_functions(path):
    try:
        module = sys.modules.get("angr")
        if module is None:
            import angr as module
        project = module.Project(
            resolve_exec(path), auto_load_libs=False, load_debug_info=False
        )
        funcs, _ = _info.functions(project)
    except Exception:
        return {}
    try:
        pic = bool(project.loader.main_object.pic)
        base = int(project.loader.main_object.mapped_base or 0) if pic else 0
    except Exception:
        base = 0
    out = {}
    for name, (start, end) in (funcs or {}).items():
        try:
            out[str(name)] = (int(start) - base, int(end) - base)
        except Exception:
            continue
    return out


def _has_jump_table(func_bytes, func_addr):
    return get_arch().has_jump_table(func_bytes, func_addr)


def _layout_hazard(blob, base, lo, hi):
    def _in_text(value):
        try:
            value = int(value)
        except (TypeError, ValueError):
            return True
        return int(lo) <= value < int(hi)

    try:
        arch = get_arch()
        if arch.layout_hazard(bytes(blob), _in_text):
            return True
        md = arch.detailed_disassembler()
        insns = list(md.disasm(bytes(blob), int(base)))
        return sum(int(insn.size) for insn in insns) != len(blob)
    except Exception:
        return True


def _peephole_function(blob, base, protected=None):
    return get_arch().peephole_function(blob, base, protected=protected)


def _reachable_addresses(blob, base):
    return get_arch().reachable_addresses(blob, base)


def _branch_targets(funcs, blobs):
    try:
        arch = get_arch()
        md = arch.detailed_disassembler()
    except Exception:
        conservative = set()
        for _name, (start, end) in (funcs or {}).items():
            try:
                conservative.add(int(end) - 1)
            except (TypeError, ValueError):
                continue
        return conservative
    targets = set()
    for name, (start, end) in funcs.items():
        try:
            blob = bytes(blobs.get(name, b""))
            if not blob:
                continue
            for insn in md.disasm(blob, int(start)):
                target = arch.immediate_target(insn)
                if target is not None:
                    targets.add(int(target))
                rel = arch.rip_relative(insn)
                if rel is not None:
                    _disp_off, disp_size, disp = rel
                    if disp_size == 4:
                        target = (
                            int(insn.address) + int(insn.size) + int(disp)
                        ) & 0xFFFFFFFFFFFFFFFF
                        targets.add(int(target))
                try:
                    for ref in arch.mem_refs(insn):
                        targets.add(int(ref))
                except Exception:
                    pass
                try:
                    for ref in arch.immediate_refs(insn):
                        targets.add(int(ref))
                except Exception:
                    pass
        except Exception:
            try:
                targets.add(int(end) - 1)
            except (TypeError, ValueError):
                pass
            continue
    return targets


def _branch_function(blob, base, protected=None):
    return get_arch().branch_function(blob, base, protected=protected)


def _prove_rewrite(before, after, base, config=None):
    try:
        from . import mca as _mca
    except Exception:  # pragma: no cover - angr is a hard dependency
        return None
    try:
        explore = {}
        if isinstance(config, dict):
            candidate = config.get("explore")
            if isinstance(candidate, dict):
                explore = candidate
        timeout = explore.get("timeout", 2.0)
        try:
            if isinstance(timeout, bool):
                raise TypeError
            timeout = float(timeout)
        except (TypeError, ValueError):
            timeout = 2.0
        if not timeout > 0:
            timeout = 2.0
        return _mca.prove(
            bytes(before),
            bytes(after),
            base=int(base),
            timeout=timeout,
            config={"explore": explore} if explore else None,
            steps=explore.get("steps"),
            states=explore.get("states"),
            branches=explore.get("branches"),
        )
    except Exception:  # pragma: no cover - defensive
        return None


def _strip_trailing_nops(blob):
    return get_arch().strip_trailing_nops(blob)


def _load_json_envelope(path):
    with open(path, encoding="utf-8", errors="replace") as fh:
        payload = loads_json(fh.read())
    if not isinstance(payload, dict) or "output" not in payload:
        raise ValueError(f"not a perf envelope: {path!r}")
    return payload


def _hotness_from_json_file(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            payload = loads_json(fh.read())
    except (OSError, ValueError) as ex:
        raise ValueError(f"cannot parse {path!r}: {ex}") from ex
    if isinstance(payload, dict) and isinstance(payload.get("output"), list):
        return _hotness_from_envelope(payload)
    frame = _data.json_frame(payload)
    if frame is None or getattr(frame, "empty", False):
        raise ValueError(f"no table data in {path!r}")
    return _hotness_from_dataframe(frame)


def _hotness_from_envelope(payload):
    output = payload.get("output") or []
    if not isinstance(output, list):
        return {}
    top_name = str(payload.get("name") or "")
    scores = {}
    if not output:
        return scores

    def _row_score(row):
        ops = 1.0
        try:
            raw_ops = float(row.get("operations", 1) or 1)
        except (TypeError, ValueError, OverflowError):
            raw_ops = 1.0
        if raw_ops != raw_ops or not math.isfinite(raw_ops) or raw_ops <= 0:
            ops = 1.0
        else:
            ops = raw_ops
        for candidate in ("cycles", "duration_time", "instructions"):
            try:
                value = float(row.get(candidate))
            except (TypeError, ValueError, OverflowError):
                continue
            if value == value and value >= 0:
                return value / ops if ops else value
        return None

    def _add(scores, name, value):
        key = _strip_run_id(name.split("(")[0].strip() or name) or name
        scores[key] = scores.get(key, 0.0) + value
        if ".." in key:
            for part in key.split(".."):
                part = _strip_run_id(part.strip())
                if part:
                    scores[part] = scores.get(part, 0.0) + value
        return scores

    if any(isinstance(r, dict) and "iteration" in r for r in output):
        grouped = {}
        for row in output:
            if not isinstance(row, dict):
                continue
            name = str(row.get("name") or "").strip()
            if not name:
                continue
            key = name.split("(")[0].strip() or name
            metric = _row_score(row)
            grouped[key] = grouped.get(key, 0.0) + (
                metric if metric is not None else 1.0
            )
        expanded = {}
        for name, value in grouped.items():
            _add(expanded, name, value)
        return expanded

    if any(isinstance(r, dict) and "address" in r for r in output):
        total = 0.0
        for row in output:
            if not isinstance(row, dict):
                continue
            for key in ("latency", "throughput"):
                try:
                    value = float(row.get(key))
                except (TypeError, ValueError, OverflowError):
                    continue
                if value == value:
                    total += value
                    break
        if total > 0:
            scores[_strip_run_id(top_name) or top_name or "unknown"] = total
        return scores

    named = [str(r.get("name") or "").strip() for r in output if isinstance(r, dict)]
    if any(named):
        grouped = {}
        for row in output:
            if not isinstance(row, dict):
                continue
            name = str(row.get("name") or "").strip()
            key = name.split("(")[0].strip() or _strip_run_id(top_name) or "unknown"
            metric = _row_score(row)
            grouped[key] = grouped.get(key, 0.0) + (
                metric if metric is not None else 1.0
            )
        for name, value in grouped.items():
            _add(scores, name, value)
        return scores

    total = 0.0
    for row in output:
        if not isinstance(row, dict):
            continue
        metric = _row_score(row)
        if metric is not None:
            total += metric
    score = total
    if score <= 0:
        score = float(len(output))
    key = _strip_run_id(top_name) or top_name or "unknown"
    return {key: score}


def _hotness_from_perf_data(path):
    try:
        if not _data.is_record(path):
            return {}
    except Exception:
        return {}
    try:
        df = _data.samples(str(path))
    except Exception as ex:
        print(
            f"warning: cannot read perf.data {path!r}: {ex}",
            file=sys.stderr,
            flush=True,
        )
        return {}
    if df is None or getattr(df, "empty", False):
        return {}
    scores = {}
    col = "sym" if "sym" in df.columns else None
    if col is None:
        return {}
    try:
        grouped = df.groupby(col)["period"].sum()
    except Exception:
        try:
            grouped = df[col].value_counts()
        except Exception:
            return {}
    for name, value in grouped.items():
        try:
            key = _strip_run_id(str(name).split("(")[0].strip() or str(name))
            scores[key] = scores.get(key, 0.0) + float(value)
        except (TypeError, ValueError, OverflowError):
            continue
    return scores


def _hotness_from_dataframe(df):
    try:
        records = df.to_dict(orient="records")
    except Exception:
        return {}
    payload = {
        "name": str(getattr(df, "attrs", {}).get("name", "") or ""),
        "file": str(getattr(df, "attrs", {}).get("file", "") or ""),
        "output": records,
    }
    try:
        return _hotness_from_envelope(payload)
    except Exception:
        return {}


def _data_sources(data):
    if data is None:
        return []
    if isinstance(data, (str, os.PathLike, pd.DataFrame)):
        items = [data]
    else:
        try:
            items = list(data)
        except TypeError:
            items = [data]
    sources = []
    for item in items:
        if isinstance(item, pd.DataFrame):
            if not item.empty:
                sources.append(item)
            continue
        try:
            text = str(item).strip()
        except Exception:
            text = ""
        if text:
            sources.append(item)
    return sources


def _function_base_name(name):
    head, sep, tail = str(name).rpartition("#")
    if sep and tail and all(c in "0123456789abcdefABCDEF" for c in tail):
        return head
    return str(name)


def _match_hotness(func_name, scores):
    if not scores:
        return 0.0
    name = _function_base_name(func_name)
    candidates = [str(func_name), name]
    try:
        demangled = str(demangle(str(func_name)))
        candidates.append(demangled)
        candidates.append(demangled.split("(")[0].strip())
        if name != str(func_name):
            demangled = str(demangle(name))
            candidates.append(demangled)
            candidates.append(demangled.split("(")[0].strip())
    except Exception:
        pass
    short = str(func_name).split("(")[0].strip()
    candidates.append(short)
    if name != str(func_name):
        candidates.append(name.split("(")[0].strip())
    for cand in list(candidates):
        base = str(cand).split("(")[0].strip()
        if base:
            candidates.append(base)
            if "::" in base:
                candidates.append(base.split("::")[-1])

    for cand in candidates:
        if cand in scores:
            try:
                value = float(scores[cand])
            except (TypeError, ValueError, OverflowError):
                continue
            if value == value and math.isfinite(value) and value > 0:
                return value
            continue
        base = _strip_run_id(cand)
        if base in scores:
            try:
                value = float(scores[base])
            except (TypeError, ValueError, OverflowError):
                continue
            if value == value and math.isfinite(value) and value > 0:
                return value
    return 0.0


def _has_fallthrough(all_funcs, blobs):
    try:
        arch = get_arch()
    except Exception:
        return True
    try:
        md = arch.detailed_disassembler()
    except Exception:
        return True
    ordered = sorted(all_funcs.items(), key=lambda kv: kv[1][0])
    for name, (_start, _end) in ordered:
        blob = blobs.get(name)
        if not blob:
            return True
        try:
            stripped, _ = arch.strip_trailing_nops(bytes(blob))
            probe = bytes(stripped) if stripped else bytes(blob)
        except Exception:
            probe = bytes(blob)
        try:
            insns = list(md.disasm(probe, int(all_funcs[name][0])))
        except Exception:
            return True
        if not insns:
            return True
        last = insns[-1]
        try:
            mnemonic = str(last.mnemonic or "").strip().lower()
        except Exception:
            return True
        if mnemonic in (
            "ret",
            "retf",
            "retq",
            "iret",
            "iretq",
            "jmp",
            "ljmp",
            "hlt",
            "ud1",
            "ud2",
        ):
            continue
        try:
            raw = bytes(last.bytes)
        except Exception:
            raw = b""
        if raw == b"\xcc" * len(raw) and raw:
            continue
        return True
    return False


def _text_coverage(all_funcs, lo, hi, text=None):
    if hi <= lo:
        return 1.0
    spans = []
    for start, end in all_funcs.values():
        try:
            s, e = max(int(start), lo), min(int(end), hi)
        except (TypeError, ValueError):
            continue
        if e > s:
            spans.append((s, e))
    spans.sort()
    missing = []
    cursor = lo
    for start, end in spans:
        if end <= cursor:
            continue
        if start > cursor:
            missing.append((cursor, start))
        cursor = max(cursor, end)
    if cursor < hi:
        missing.append((cursor, hi))
    uncovered = 0
    text_len = None
    if text is not None:
        try:
            text_len = len(bytes(text))
        except Exception:
            text_len = None
    for start, end in missing:
        size = end - start
        if text is not None and text_len is not None and text_len >= hi - lo:
            try:
                blob = bytes(text[start - lo : end - lo])
                stripped, _ = _strip_trailing_nops(blob)
                if not stripped:
                    continue
                size = len(stripped)
            except Exception:
                pass
        uncovered += size
    return 1.0 - (uncovered / float(hi - lo))


def _parse_eh_frame(data):
    entries = []
    off = 0
    size = len(data)
    while off + 8 <= size:
        try:
            (length,) = struct.unpack_from("<I", data, off)
        except struct.error:
            break
        if length == 0:
            break
        if length == 0xFFFFFFFF:
            raise ValueError("64-bit .eh_frame entries are not supported")
        if length < 4:
            raise ValueError("truncated .eh_frame entry")
        end = off + 4 + length
        if end > size:
            raise ValueError("truncated .eh_frame entry")
        try:
            (cid,) = struct.unpack_from("<I", data, off + 4)
        except struct.error:
            break
        if cid == 0:
            entries.append({"kind": "cie", "offset": off, "end": end})
        else:
            cie_off = off + 4 - int(cid)
            entries.append(
                {"kind": "fde", "offset": off, "end": end, "cie_off": cie_off}
            )
        off = end
    return entries


def _read_uleb(data, pos):
    value = 0
    shift = 0
    start = pos
    terminated = False
    while pos < len(data):
        if pos - start >= 10:
            raise ValueError("truncated ULEB128 value")
        byte = data[pos]
        pos += 1
        value |= (byte & 0x7F) << shift
        shift += 7
        if not byte & 0x80:
            terminated = True
            break
    if not terminated:
        raise ValueError("truncated ULEB128 value")
    return value, pos


def _read_sleb(data, pos):
    value = 0
    shift = 0
    byte = 0
    start = pos
    terminated = False
    while pos < len(data):
        if pos - start >= 10:
            raise ValueError("truncated SLEB128 value")
        byte = data[pos]
        pos += 1
        value |= (byte & 0x7F) << shift
        shift += 7
        if not byte & 0x80:
            if byte & 0x40:
                value -= 1 << shift
            terminated = True
            break
    if not terminated:
        raise ValueError("truncated SLEB128 value")
    return value, pos


def _encoded_size(enc):
    fmt = int(enc) & 0x0F
    if fmt == 0x00:
        return 8
    if fmt == 0x02:
        return 2
    if fmt == 0x03:
        return 4
    if fmt == 0x04:
        return 8
    if fmt == 0x0A:
        return 2
    if fmt == 0x0B:
        return 4
    if fmt == 0x0C:
        return 8
    return None


def _read_encoded(data, pos, enc, section_addr=0, base=0, size=None):
    if enc is None or int(enc) == 0xFF or int(enc) & 0x80:
        return None
    fmt = int(enc) & 0x0F
    start = pos
    try:
        if fmt == 0x00:
            (raw,) = struct.unpack_from("<Q", data, pos)
            pos += 8
            value = int(raw)
        elif fmt == 0x02:
            (raw,) = struct.unpack_from("<H", data, pos)
            pos += 2
            value = int(raw)
        elif fmt == 0x03:
            (raw,) = struct.unpack_from("<I", data, pos)
            pos += 4
            value = int(raw)
        elif fmt == 0x04:
            (raw,) = struct.unpack_from("<Q", data, pos)
            pos += 8
            value = int(raw)
        elif fmt == 0x09:
            value, pos = _read_sleb(data, pos)
        elif fmt == 0x0A:
            (raw,) = struct.unpack_from("<h", data, pos)
            pos += 2
            value = int(raw)
        elif fmt == 0x0B:
            (raw,) = struct.unpack_from("<i", data, pos)
            pos += 4
            value = int(raw)
        elif fmt == 0x0C:
            (raw,) = struct.unpack_from("<q", data, pos)
            pos += 8
            value = int(raw)
        else:
            return None
    except (struct.error, ValueError):
        return None
    if pos == start:
        return None
    app = int(enc) & 0x70
    if app == 0x10:
        if fmt == 0x02 and value >= 0x8000:
            value -= 0x10000
        elif fmt == 0x03 and value >= 0x80000000:
            value -= 0x100000000
        value += int(section_addr) + start
    elif app == 0x30:
        value += int(base)
    elif app not in (0x00,):
        return None
    value &= 0xFFFFFFFFFFFFFFFF
    if size is not None and pos - start != int(size):
        return None
    return value, pos


def _write_encoded(out, pos, enc, value, section_addr=0, base=0):
    if enc is None or int(enc) == 0xFF or int(enc) & 0x80:
        return False
    fmt = int(enc) & 0x0F
    app = int(enc) & 0x70
    if app not in (0x00, 0x10, 0x30):
        return False
    value = int(value)
    if app == 0x10:
        value -= int(section_addr) + int(pos)
    elif app == 0x30:
        value -= int(base)
    try:
        if fmt == 0x00:
            struct.pack_into("<Q", out, pos, value & 0xFFFFFFFFFFFFFFFF)
            return True
        if fmt == 0x02:
            if app == 0x10:
                if not -(2**15) <= value < 2**15:
                    return False
                struct.pack_into("<H", out, pos, value & 0xFFFF)
                return True
            if not 0 <= value <= 0xFFFF:
                return False
            struct.pack_into("<H", out, pos, value)
            return True
        if fmt == 0x03:
            if app == 0x10:
                if not -(2**31) <= value < 2**31:
                    return False
                struct.pack_into("<i", out, pos, value)
                return True
            if not 0 <= value <= 0xFFFFFFFF:
                return False
            struct.pack_into("<I", out, pos, value)
            return True
        if fmt == 0x04:
            struct.pack_into("<Q", out, pos, value & 0xFFFFFFFFFFFFFFFF)
            return True
        if fmt == 0x0A:
            if not -(2**15) <= value < 2**15:
                return False
            struct.pack_into("<h", out, pos, value)
            return True
        if fmt == 0x0B:
            if not -(2**31) <= value < 2**31:
                return False
            struct.pack_into("<i", out, pos, value)
            return True
        if fmt == 0x0C:
            if not -(2**63) <= value < 2**63:
                return False
            struct.pack_into("<q", out, pos, value)
            return True
    except struct.error:
        return False
    return False


def _eh_frame_pointer_encoding(data, cie_off):
    try:
        pos = int(cie_off) + 4
        (_length,) = struct.unpack_from("<I", data, int(cie_off))
        (cid,) = struct.unpack_from("<I", data, pos)
        if cid != 0:
            return None
        pos += 4
        version = data[pos]
        pos += 1
        aug_end = data.index(b"\x00", pos)
        aug = data[pos:aug_end].decode("ascii", "replace")
        pos = aug_end + 1
        _code, pos = _read_uleb(data, pos)
        _data, pos = _read_sleb(data, pos)
        if version == 1:
            pos += 1
        else:
            _ret, pos = _read_uleb(data, pos)
            if version >= 4:
                if pos + 2 > len(data):
                    return None
                pos += 2
        if not aug.startswith("z"):
            return None
        aug_size, pos = _read_uleb(data, pos)
        aug_end = pos + aug_size
        enc = None
        idx = 1
        while idx < len(aug):
            ch = aug[idx]
            idx += 1
            if ch == "L":
                pos += 1
            elif ch == "R":
                if pos >= aug_end:
                    return None
                enc = data[pos]
                pos += 1
            elif ch == "P":
                if pos >= aug_end:
                    return None
                penc = data[pos]
                pos += 1
                size = _encoded_size(penc)
                if size is None:
                    return None
                pos += size
            elif ch == "S":
                continue
            else:
                break
        return enc
    except Exception:
        return None


def _range_items(old_to_new):
    return sorted(
        (int(old_lo), int(old_hi), int(new_lo), int(new_hi))
        for (old_lo, old_hi), (new_lo, new_hi) in (old_to_new or {}).items()
    )


def _range_lookup(addr, items, starts):
    try:
        value = int(addr)
    except (TypeError, ValueError):
        return None
    index = bisect.bisect_right(starts, value) - 1
    if index < 0:
        return None
    old_lo, old_hi, new_lo, new_hi = items[index]
    if old_lo <= value < old_hi:
        return old_lo, old_hi, new_lo, new_hi
    return None


def _patch_eh_frame(data, old_to_new, section_addr=0):
    out = bytearray(data)
    rows = []
    updated = 0
    items = _range_items(old_to_new)
    starts = [item[0] for item in items]

    def _remap_cached(addr):
        found = _range_lookup(addr, items, starts)
        if found is None:
            return None, None
        old_lo, _old_hi, new_lo, new_hi = found
        offset = int(addr) - old_lo
        if offset >= new_hi - new_lo:
            return None, None
        return new_lo + offset, new_hi

    for entry in _parse_eh_frame(bytes(out)):
        if entry["kind"] != "fde":
            continue
        off = entry["offset"]
        body = off + 8
        enc = _eh_frame_pointer_encoding(bytes(out), entry.get("cie_off", -1))
        if enc is None:
            raise ValueError("cannot parse .eh_frame pointer encoding")
        size = _encoded_size(enc)
        if size is None:
            raise ValueError("cannot update variable-length .eh_frame pointers")
        decoded = _read_encoded(
            bytes(out),
            body,
            enc,
            section_addr=section_addr,
            base=section_addr,
            size=size,
        )
        if decoded is None:
            raise ValueError("cannot decode .eh_frame FDE")
        pc, _ = decoded
        mapped, limit = _remap_cached(pc)
        fmt = int(enc) & 0x0F
        range_decoded = _read_encoded(bytes(out), body + size, fmt)
        if range_decoded is None:
            raise ValueError("cannot decode .eh_frame FDE range")
        span, _ = range_decoded
        if mapped is None:
            continue
        if limit is not None and span > limit - mapped:
            span = max(1, limit - mapped)
        rows.append((body, enc, size, mapped, span))
    for body, enc, size, mapped, span in rows:
        if not _write_encoded(
            out, body, enc, mapped, section_addr=section_addr, base=section_addr
        ):
            raise ValueError("cannot encode .eh_frame FDE address")
        fmt = int(enc) & 0x0F
        if not _write_encoded(out, body + size, fmt, span):
            raise ValueError("cannot encode .eh_frame FDE range")
        updated += 1
    return bytes(out), updated


def _patch_eh_frame_hdr(data, old_to_new, section_addr=0):
    out = bytearray(data)
    if len(out) < 4 or int(out[0]) != 1:
        return bytes(out), 0
    ptr_enc, count_enc, table_enc = int(out[1]), int(out[2]), int(out[3])
    pos = 4
    decoded = _read_encoded(
        bytes(out), pos, ptr_enc, section_addr=section_addr, base=section_addr
    )
    if decoded is None:
        raise ValueError("cannot decode .eh_frame_hdr pointer")
    _, pos = decoded
    count_decoded = _read_encoded(bytes(out), pos, count_enc)
    if count_decoded is None:
        raise ValueError("cannot decode .eh_frame_hdr count")
    count, pos = count_decoded
    if table_enc == 0xFF or count == 0:
        return bytes(out), 0
    if (table_enc & 0x0F) in (0x01, 0x09):
        raise ValueError("cannot update variable-length .eh_frame_hdr entries")
    try:
        count_int = int(count)
    except (TypeError, ValueError):
        raise ValueError("cannot decode .eh_frame_hdr count")
    if count_int < 0:
        raise ValueError("cannot decode .eh_frame_hdr count")
    table = pos
    entries = []
    size = _encoded_size(table_enc)
    if size is None:
        raise ValueError("cannot update .eh_frame_hdr table")
    if table + count_int * size * 2 > len(out):
        raise ValueError("cannot decode .eh_frame_hdr table")
    items = _range_items(old_to_new)
    starts = [item[0] for item in items]
    updated = 0
    for idx in range(count_int):
        at = table + idx * size * 2
        decoded = _read_encoded(
            bytes(out), at, table_enc, section_addr=section_addr, base=section_addr
        )
        if decoded is None:
            raise ValueError("cannot decode .eh_frame_hdr entry")
        pc, after = decoded
        target = _read_encoded(
            bytes(out), after, table_enc, section_addr=section_addr, base=section_addr
        )
        if target is None:
            raise ValueError("cannot decode .eh_frame_hdr entry")
        fde, _ = target
        found = _range_lookup(pc, items, starts)
        if found is None:
            entries.append((pc, fde))
            continue
        old_lo, _old_hi, new_lo, new_hi = found
        try:
            offset = int(pc) - old_lo
        except (TypeError, ValueError):  # pragma: no cover
            entries.append((pc, fde))
            continue
        if offset >= new_hi - new_lo:
            entries.append((pc, fde))
            continue
        entries.append((new_lo + offset, fde))
        updated += 1
    if not updated:
        return bytes(out), 0
    entries.sort(key=lambda item: item[0])
    for idx, (pc, fde) in enumerate(entries):
        at = table + idx * size * 2
        if not _write_encoded(
            out, at, table_enc, pc, section_addr=section_addr, base=section_addr
        ):
            raise ValueError("cannot encode .eh_frame_hdr address")
        if not _write_encoded(
            out,
            at + size,
            table_enc,
            fde,
            section_addr=section_addr,
            base=section_addr,
        ):
            raise ValueError("cannot encode .eh_frame_hdr FDE pointer")
    return bytes(out), updated


def _remap_factory(old_to_new):
    items = _range_items(old_to_new)
    starts = [item[0] for item in items]

    def _remap(old_addr):
        found = _range_lookup(old_addr, items, starts)
        if found is None:
            return None
        old_lo, _old_hi, new_lo, new_hi = found
        offset = int(old_addr) - old_lo
        if offset >= new_hi - new_lo:
            return None
        return new_lo + offset

    return _remap


def _section_file_offset(sections, vaddr):
    try:
        vaddr = int(vaddr)
    except (TypeError, ValueError):
        return None
    for start, offset, size in sections:
        if start <= vaddr < start + size:
            return offset + (vaddr - start)
    return None


def _fixup_layout_image(
    real, original_image, text_sec, text_lo, funcs, blobs, old_to_new, fixup_stats
):

    _remap = _remap_factory(old_to_new)
    arch = get_arch()
    fixup_stats.setdefault("relr", 0)
    with open(real, "rb") as fh:
        elffile = ELFFile(fh)
        exec_secs = []
        for sec in elffile.iter_sections():
            try:
                flags = int(sec.header["sh_flags"])
                if not flags & 0x4:
                    continue
                exec_secs.append(
                    (
                        sec.name,
                        int(sec.header["sh_addr"]),
                        int(sec.header["sh_offset"]),
                        int(sec.header["sh_size"]),
                    )
                )
            except Exception:
                continue
        try:
            e_entry = int(elffile.header["e_entry"])
        except Exception:
            e_entry = None
    new_image = bytearray(original_image)

    new_text = bytearray(b"\xcc" * text_sec["size"])
    range_to_blob = {
        (start, end): blobs.get(name, b"") for name, (start, end) in funcs.items()
    }
    for (old_lo, old_hi), (new_lo, _new_hi) in old_to_new.items():
        blob = range_to_blob.get((old_lo, old_hi), b"")
        off = new_lo - text_lo
        if off < 0 or off + len(blob) > len(new_text):
            raise ValueError("layout places a function outside .text")
        new_text[off : off + len(blob)] = blob
    new_image[text_sec["offset"] : text_sec["offset"] + text_sec["size"]] = bytes(
        new_text
    )

    def _patch_rel(blob_arr, insn_addr, size, new_disp):
        if arch.patch_branch(blob_arr, insn_addr, size, new_disp):
            return True
        if size in (2, 3):
            raise ValueError(
                "short branch out of range after layout; "
                "refusing to expand (safe fallback)"
            )
        if size in (5, 6):
            raise ValueError("branch target out of range after layout")
        raise ValueError(f"cannot patch branch size {size} after layout")

    md = arch.detailed_disassembler()
    for sec_name, sec_addr, sec_off, sec_size in exec_secs:
        if sec_name == ".text":
            for (old_lo, old_hi), (new_lo, _new_hi) in old_to_new.items():
                blob = range_to_blob.get((old_lo, old_hi), b"")
                try:
                    reachable = _reachable_addresses(blob, old_lo) or None
                except Exception:
                    reachable = None
                for insn in md.disasm(bytes(blob), old_lo):
                    if reachable is not None and int(insn.address) not in reachable:
                        continue
                    size = int(insn.size)
                    new_addr = new_lo + (int(insn.address) - old_lo)
                    new_off = (new_addr - text_lo) + text_sec["offset"]
                    old_target = arch.immediate_target(insn)
                    if old_target is not None:
                        mapped = _remap(old_target)
                        new_target = mapped if mapped is not None else old_target
                        new_disp = new_target - (new_addr + size)
                        if _patch_rel(new_image, new_off, size, int(new_disp)):
                            fixup_stats["rel32"] += 1
                    rel = arch.rip_relative(insn)
                    if rel is None:
                        continue
                    disp_off, disp_size, cur_disp = rel
                    if disp_size != 4:
                        continue
                    old_target = (
                        int(insn.address) + size + int(cur_disp)
                    ) & 0xFFFFFFFFFFFFFFFF
                    mapped = _remap(old_target)
                    new_target = mapped if mapped is not None else old_target
                    new_disp = new_target - (new_addr + size)
                    if not -(2**31) <= new_disp < 2**31:
                        raise ValueError(
                            "RIP-relative target out of range after layout"
                        )
                    try:
                        struct.pack_into(
                            "<i",
                            new_image,
                            new_off + int(disp_off),
                            int(new_disp),
                        )
                        fixup_stats["rip"] += 1
                    except struct.error as ex:
                        raise ValueError(
                            "RIP-relative target out of range after layout"
                        ) from ex
        else:
            blob = bytes(new_image[sec_off : sec_off + sec_size])
            patched = bytearray(blob)
            changed = False
            for insn in md.disasm(bytes(blob), sec_addr):
                size = int(insn.size)
                ioff = int(insn.address) - sec_addr
                old_target = arch.immediate_target(insn)
                if old_target is not None:
                    mapped = _remap(old_target)
                    if mapped is not None:
                        new_disp = mapped - (int(insn.address) + size)
                        if size in (2, 3) and not -128 <= new_disp <= 127:
                            raise ValueError("short branch out of range after layout")
                        if size in (5, 6) and not -(2**31) <= new_disp < 2**31:
                            raise ValueError("branch target out of range after layout")
                        if size not in (2, 3, 5, 6):
                            raise ValueError(
                                f"cannot patch branch size {size} after layout"
                            )
                        if not arch.patch_branch(patched, ioff, size, int(new_disp)):
                            raise ValueError(
                                f"cannot patch branch size {size} after layout"
                            )
                        fixup_stats["rel32"] += 1
                        changed = True
                rel = arch.rip_relative(insn)
                if rel is None:
                    continue
                disp_off, disp_size, cur_disp = rel
                if disp_size != 4:
                    continue
                old_target = (
                    int(insn.address) + size + int(cur_disp)
                ) & 0xFFFFFFFFFFFFFFFF
                mapped = _remap(old_target)
                if mapped is None:
                    continue
                new_disp = mapped - (int(insn.address) + size)
                if not -(2**31) <= new_disp < 2**31:
                    raise ValueError("RIP-relative target out of range after layout")
                try:
                    struct.pack_into("<i", patched, ioff + int(disp_off), int(new_disp))
                    fixup_stats["rip"] += 1
                    changed = True
                except struct.error as ex:
                    raise ValueError(
                        "RIP-relative target out of range after layout"
                    ) from ex
            if changed:
                new_image[sec_off : sec_off + sec_size] = bytes(patched)

    if e_entry is not None:
        mapped_entry = _remap(e_entry)
        if mapped_entry is not None and mapped_entry != e_entry:
            try:
                is_64le = (
                    len(original_image) >= 6
                    and original_image[0:4] == b"\x7fELF"
                    and original_image[4] == 2
                    and original_image[5] == 1
                )
            except Exception:
                is_64le = False
            if is_64le:
                try:
                    struct.pack_into("<Q", new_image, 24, int(mapped_entry))
                except struct.error as ex:
                    raise ValueError("cannot update entry point") from ex
            else:
                raise ValueError("cannot update entry point of non-64-bit-LE ELF")

    with open(real, "rb") as fh:
        elffile3 = ELFFile(fh)
        rela_secs = []
        relr_secs = []
        alloc_secs = []
        dynamic_relr = False
        for sec in elffile3.iter_sections():
            try:
                sh_type = sec.header["sh_type"]
                sh_offset = int(sec.header["sh_offset"])
                sh_size = int(sec.header["sh_size"])
            except Exception:
                continue
            try:
                sh_addr = int(sec.header["sh_addr"])
            except Exception:
                sh_addr = 0
            try:
                sh_flags = int(sec.header["sh_flags"])
            except Exception:
                sh_flags = 0
            try:
                if sh_flags & 0x2 and sh_type not in ("SHT_NOBITS", 8):
                    alloc_secs.append((sh_addr, sh_offset, sh_size))
                if sh_type in ("SHT_RELA", "SHT_REL"):
                    rela_secs.append(
                        (
                            sec.name,
                            sh_offset,
                            int(sec.header["sh_entsize"] or 24),
                            sh_size,
                        )
                    )
                elif sh_type in ("SHT_RELR", 19):
                    relr_secs.append(
                        (
                            sec.name,
                            sh_offset,
                            int(sec.header["sh_entsize"] or 8),
                            sh_size,
                        )
                    )
            except Exception:
                continue
        try:
            dynamic = elffile3.get_section_by_name(".dynamic")
        except Exception:
            dynamic = None
        if dynamic is not None:
            try:
                tags = list(dynamic.iter_tags())
            except Exception:
                tags = []
            for tag in tags:
                try:
                    if tag.entry.d_tag in ("DT_RELR", 36) and int(tag.entry.d_val):
                        dynamic_relr = True
                        break
                except Exception:
                    continue
    if dynamic_relr and not relr_secs:
        raise ValueError("DT_RELR is present without a RELR section")

    items = _range_items(old_to_new)
    starts = [item[0] for item in items]
    for _rn, sec_off, entsize, sec_size in rela_secs:
        if entsize != 24:
            if sec_size > 0:
                raise ValueError("unsupported relocation entry size")
            continue
        for at in range(sec_off, sec_off + sec_size, entsize):
            try:
                r_off, r_info, r_add = struct.unpack_from("<QQq", original_image, at)
            except struct.error:
                continue
            if _range_lookup(r_off, items, starts) is not None:
                raise ValueError("relocation points inside moved .text (safe fallback)")
            reloc_type = int(r_info) & 0xFFFFFFFF
            try:
                add = int(r_add) & 0xFFFFFFFFFFFFFFFF
            except Exception:
                continue
            mapped = _remap(add)
            if mapped is None and text_lo <= add < text_lo + text_sec["size"]:
                raise ValueError(
                    "relocation target points into rewritten .text (safe fallback)"
                )
            if reloc_type not in (8, 37):
                if mapped is not None:
                    raise ValueError(
                        "relocation target moved but relocation type "
                        f"{reloc_type} is not supported (safe fallback)"
                    )
                continue
            if mapped is None:
                continue
            try:
                struct.pack_into("<q", new_image, at + 16, int(mapped))
                fixup_stats["rela"] += 1
            except struct.error:
                continue

    for _rn, sec_off, entsize, sec_size in relr_secs:
        if entsize not in (0, 8):
            if sec_size > 0:
                raise ValueError("unsupported RELR entry size")
            continue
        if sec_size % 8:
            raise ValueError("truncated RELR relocation section")
        relr = original_image[sec_off : sec_off + sec_size]
        for loc in _relr_relocations(relr):
            if _range_lookup(loc, items, starts) is not None:
                raise ValueError(
                    "RELR relocation points inside moved .text (safe fallback)"
                )
            at = _section_file_offset(alloc_secs, loc)
            if at is None:
                raise ValueError("cannot map a RELR relocation target")
            if at < 0 or at + 8 > len(new_image):
                raise ValueError("RELR relocation target is outside the image")
            try:
                (add,) = struct.unpack_from("<Q", new_image, at)
            except struct.error as ex:  # pragma: no cover
                raise ValueError("cannot read a RELR relocation target") from ex
            mapped = _remap(add)
            if mapped is None and text_lo <= add < text_lo + text_sec["size"]:
                raise ValueError(
                    "RELR target points into rewritten .text (safe fallback)"
                )
            if mapped is None:
                continue
            struct.pack_into("<Q", new_image, at, int(mapped) & 0xFFFFFFFFFFFFFFFF)
            fixup_stats["relr"] += 1

    with open(real, "rb") as fh:
        elffile4 = ELFFile(fh)
        frame_secs = []
        hdr_secs = []
        for sec in elffile4.iter_sections():
            try:
                if sec.name == ".eh_frame":
                    frame_secs.append(
                        (
                            int(sec.header["sh_addr"]),
                            int(sec.header["sh_offset"]),
                            int(sec.header["sh_size"]),
                        )
                    )
                elif sec.name == ".eh_frame_hdr":
                    hdr_secs.append(
                        (
                            int(sec.header["sh_addr"]),
                            int(sec.header["sh_offset"]),
                            int(sec.header["sh_size"]),
                        )
                    )
            except Exception:
                continue
    for sec_addr, sec_off, sec_size in frame_secs:
        orig_frame = bytes(original_image[sec_off : sec_off + sec_size])
        new_frame, updated = _patch_eh_frame(orig_frame, old_to_new, sec_addr)
        new_image[sec_off : sec_off + sec_size] = new_frame
        fixup_stats["eh_frame"] += int(updated)
    for sec_addr, sec_off, sec_size in hdr_secs:
        orig_hdr = bytes(original_image[sec_off : sec_off + sec_size])
        new_hdr, updated = _patch_eh_frame_hdr(orig_hdr, old_to_new, sec_addr)
        new_image[sec_off : sec_off + sec_size] = new_hdr
        fixup_stats["eh_frame_hdr"] += int(updated)

    with open(real, "rb") as fh:
        elffile5 = ELFFile(fh)
        sym_secs = []
        text_sections = set()
        for index, sec in enumerate(elffile5.iter_sections()):
            try:
                if sec.name == ".text":
                    text_sections.add(index)
                is_sym = sec.header["sh_type"] in ("SHT_SYMTAB", "SHT_DYNSYM")
                if not is_sym and sec.name not in (".symtab", ".dynsym"):
                    continue
                sym_secs.append(
                    (
                        sec.name,
                        int(sec.header["sh_offset"]),
                        int(sec.header["sh_entsize"] or 24),
                        int(sec.header["sh_size"]),
                    )
                )
            except Exception:
                continue
    items = _range_items(old_to_new)
    starts = [item[0] for item in items]
    for _sn, sec_off, entsize, sec_size in sym_secs:
        if entsize != 24:
            if sec_size > 0:
                raise ValueError("unsupported symbol entry size")
            continue
        for idx in range(sec_size // entsize):
            at = sec_off + idx * entsize
            try:
                _a, st_info, _c, st_shndx, st_value, st_size = struct.unpack_from(
                    "<IBBHQQ", original_image, at
                )
            except struct.error:
                continue
            try:
                value = int(st_value)
                size = int(st_size)
                sym_type = int(st_info) & 0x0F
                section = int(st_shndx)
            except Exception:
                continue
            if section not in text_sections or sym_type not in (0, 1, 2, 10):
                continue
            found = _range_lookup(value, items, starts)
            if found is None:
                continue
            old_lo, _old_hi, new_lo, new_hi = found
            try:
                struct.pack_into("<Q", new_image, at + 8, int(new_lo + value - old_lo))
                if sym_type in (2, 10) and size > 0 and value == old_lo:
                    struct.pack_into("<Q", new_image, at + 16, int(new_hi - new_lo))
            except struct.error:
                continue
    return new_image


def _verify_text(new_text, base, old_to_new=None):
    return get_arch().verify_text(new_text, base, old_to_new)
