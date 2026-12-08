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

"""DWARF debug information helpers.

`perf analyze -e field-name,field-offset,field-size` uses this module to name
the struct field a memory operand touches (`record.value`, `item->pair.other`,
...). It also provides the source line lookup used by `-e source` and the
debug-info detection used by the analyzer. Columns stay blank when the object
carries no DWARF information or when an operand cannot be tied to a field.
"""

from __future__ import annotations

import bisect
import io
import os
import re
from functools import lru_cache

from elftools.dwarf.descriptions import describe_form_class
from elftools.dwarf.dwarf_expr import DWARFExprParser
from elftools.dwarf.locationlists import LocationEntry, LocationExpr, LocationParser
from elftools.elf.elffile import ELFFile

from .arch import arch as get_arch

FIELD_COLUMNS = ("field-name", "field-offset", "field-size")
_FIELD = (None, None, None)
_RETURN_LINE = re.compile(r"\breturn\b")

_STRUCT_TAGS = frozenset(
    {"DW_TAG_structure_type", "DW_TAG_union_type", "DW_TAG_class_type"}
)
_POINTER_TAGS = frozenset(
    {
        "DW_TAG_pointer_type",
        "DW_TAG_reference_type",
        "DW_TAG_rvalue_reference_type",
    }
)
_QUALIFIER_TAGS = frozenset(
    {
        "DW_TAG_typedef",
        "DW_TAG_const_type",
        "DW_TAG_volatile_type",
        "DW_TAG_restrict_type",
        "DW_TAG_atomic_type",
        "DW_TAG_immutable_type",
        "DW_TAG_packed_type",
        "DW_TAG_shared_type",
    }
)
_ARRAY_TAG = "DW_TAG_array_type"
_SUBRANGE_TAG = "DW_TAG_subrange_type"
_BASE_ADDRESS = -1


def field_rows(path, insns, bias=0):
    """Return `(name, offset, size)` for every instruction in `insns`."""
    index = _field_index(str(path), int(bias or 0))
    if index is None:
        return [_FIELD] * len(insns or ())
    index.reset()
    return [index.resolve(insn) for insn in insns or ()]


@lru_cache(maxsize=8)
def _field_index(path, bias):
    try:
        return _FieldIndex(path, bias)
    except Exception:
        return None


class _FieldIndex:
    def __init__(self, path, bias=0):
        with open(path, "rb") as handle:
            elf = ELFFile(io.BytesIO(handle.read()))
        if not elf.has_dwarf_info(strict=True):
            raise ValueError(f"{path!r} has no DWARF information")
        self._elf = elf  # keeps the DWARF streams alive
        self._dwarf = elf.get_dwarf_info()
        self._bias = int(bias or 0)
        self._arch = get_arch()
        self._relocatable = str(elf.header.e_type) == "ET_REL"
        self._locations = LocationParser(self._dwarf.location_lists())
        self._parsers = {}
        self._names = {}
        self._sizes = {}
        self._members = {}
        self._globals = []
        self._functions = []
        self._frames = []
        self._frame_starts = []
        self._env = {}
        self._env_address = None
        self._env_size = 0
        self._env_function = None
        self._collect()

    # -- collection ------------------------------------------------------

    def _collect(self):
        for cu in self._dwarf.iter_CUs():
            top = cu.get_top_DIE()
            if top.tag != "DW_TAG_compile_unit":  # pragma: no cover - defensive
                continue
            self._walk(cu, top, in_function=False)
        functions = [item for item in self._functions if item[1] > item[0]]
        functions.sort(key=lambda item: item[0])
        self._functions = functions
        self._function_starts = [item[0] for item in functions]
        self._collect_frames()
        globals_ = sorted(
            (item for item in self._globals if item[1] > item[0]),
            key=lambda item: (item[0], -(item[1] - item[0])),
        )
        self._globals = globals_
        self._global_starts = [item[0] for item in globals_]
        self._global_max = []
        reach = 0
        for _lo, hi, _name, _type in globals_:
            reach = max(reach, hi)
            self._global_max.append(reach)

    def _walk(self, cu, die, in_function):
        for child in die.iter_children():
            tag = child.tag
            if tag == "DW_TAG_namespace":
                self._walk(cu, child, in_function=in_function)
            elif tag == "DW_TAG_subprogram":
                self._collect_function(cu, child)
            elif tag == "DW_TAG_variable" and not in_function:
                self._collect_global(cu, child)

    def _collect_global(self, cu, die):
        name = self._name(die)
        if name:
            name = self._qualified(die, name)
        if not name or not self._has_location(die):
            return
        type_die = self._type_die(die)
        if type_die is None:  # pragma: no cover - malformed DWARF
            return
        addr = self._static_address(cu, die)
        if addr is None:  # pragma: no cover - relocatable/indirect location
            return
        size = self._size(type_die) or 1
        self._globals.append(
            (
                addr,
                addr + max(1, int(size)),
                name,
                type_die,
            )
        )

    def _collect_function(self, cu, die):
        lo, hi = self._range(cu, die)
        if lo is None or hi is None or hi <= lo:
            return
        params = []
        for child in die.iter_children():
            tag = child.tag
            if tag not in ("DW_TAG_formal_parameter", "DW_TAG_variable"):
                continue
            type_die = self._type_die(child)
            pointee = self._pointee(type_die)
            if pointee is None or self._name(pointee) is None:
                continue
            name = self._name(child)
            if not name:  # pragma: no cover - unnamed parameter
                continue
            params.append((child, cu, name, pointee, tag == "DW_TAG_formal_parameter"))
        if not params:
            return
        self._functions.append((lo, hi, params, self._frame_base(cu, die)))

    def _collect_frames(self):
        try:
            entries = (
                self._dwarf.EH_CFI_entries()
                if self._dwarf.has_EH_CFI()
                else self._dwarf.CFI_entries()
            )
        except Exception:  # pragma: no cover - malformed CFI
            return
        frames = []
        for entry in entries or ():
            if not hasattr(entry, "get_decoded"):
                continue
            header = getattr(entry, "header", None)
            try:
                start = int(header["initial_location"])
                size = int(header["address_range"])
                decoded = entry.get_decoded()
                rows = list(decoded.table)
            except Exception:  # pragma: no cover - malformed CFI
                continue
            if size <= 0:  # pragma: no cover - defensive
                continue
            points = []
            for row in rows:
                try:
                    pc = int(row["pc"])
                    cfa = row["cfa"]
                    if cfa is None or cfa.reg is None or cfa.expr is not None:
                        continue
                    points.append((pc, int(cfa.reg), int(cfa.offset)))
                except Exception:  # pragma: no cover - malformed CFI
                    continue
            if points:  # pragma: no branch
                points.sort()
                frames.append((start, start + size, points))
        frames.sort(key=lambda item: item[0])
        self._frames = frames
        self._frame_starts = [item[0] for item in frames]

    def _frame_base(self, cu, die):
        for expr in self._expressions(die, attr_name="DW_AT_frame_base"):
            try:
                ops = self._parser(cu).parse_expr(bytes(expr))
            except Exception:  # pragma: no cover - malformed DWARF
                continue
            if len(ops) != 1:  # pragma: no cover - defensive
                continue
            if ops[0].op_name == "DW_OP_call_frame_cfa":
                return ("cfa",)
        return None

    def _cfa(self, address):
        if not self._frames:  # pragma: no cover - no CFI
            return None
        index = bisect.bisect_right(self._frame_starts, address) - 1
        if index < 0:  # pragma: no cover - defensive
            return None
        start, end, points = self._frames[index]
        if not (start <= address < end):  # pragma: no cover - defensive
            return None
        row = bisect.bisect_right([point[0] for point in points], address) - 1
        if row < 0:  # pragma: no cover - defensive
            return None
        _pc, reg, offset = points[row]
        return self._arch.register_name(reg), offset

    def _frame_offset(self, function, address, base, displacement):
        frame = function[3] if len(function) > 3 else None
        if not frame:  # pragma: no cover - no frame base
            return None
        if frame[0] == "cfa":
            cfa = self._cfa(address)
            if cfa is None or cfa[0] != base:
                return None
            return displacement - cfa[1]
        return None  # pragma: no cover - only cfa frames are tracked

    # -- type helpers ----------------------------------------------------

    def _name(self, die):
        if die is None:  # pragma: no cover - defensive
            return None
        key = (id(die.cu), die.offset)
        if key in self._names:
            return self._names[key]
        self._names[key] = None
        attr = self._attr(die, "DW_AT_name")
        name = None
        if attr is not None:
            value = attr.value
            try:
                name = bytes(value).decode("utf-8", "replace")
            except Exception:  # pragma: no cover - unusual name form
                name = str(value)
        self._names[key] = name
        return name

    def _qualified(self, die, name):
        parts = self._namespace_parts(die)
        if not parts:
            for ref in ("DW_AT_specification", "DW_AT_abstract_origin"):
                target = self._reference(die, ref)
                if target is None:
                    continue
                parts = self._namespace_parts(target)
                if parts:
                    break
        return "::".join([*reversed(parts), name]) if parts else name

    def _namespace_parts(self, die):
        parts = []
        parent = die.get_parent()
        guard = 0
        while parent is not None and guard < 64:
            if parent.tag == "DW_TAG_namespace":
                part = parent.attributes.get("DW_AT_name")
                if part is not None:
                    try:
                        parts.append(bytes(part.value).decode("utf-8", "replace"))
                    except Exception:  # pragma: no cover - unusual name form
                        pass
            parent = parent.get_parent()
            guard += 1
        return parts

    def _attr(self, die, attr):
        if die is None:  # pragma: no cover - defensive
            return None
        found = die.attributes.get(attr)
        if found is not None:
            return found
        for ref in ("DW_AT_specification", "DW_AT_abstract_origin"):
            target = self._reference(die, ref)
            if target is None:
                continue
            found = self._attr(target, attr)
            if found is not None:
                return found
        return None

    def _reference(self, die, attr):
        try:
            if attr not in die.attributes:
                return None
            return die.get_DIE_from_attribute(attr)
        except Exception:  # pragma: no cover - malformed DWARF
            return None

    def _type_die(self, die):
        if die is None:  # pragma: no cover - defensive
            return None
        found = self._reference(die, "DW_AT_type")
        if found is not None:
            return found
        for ref in ("DW_AT_specification", "DW_AT_abstract_origin"):
            target = self._reference(die, ref)
            if target is None:
                continue
            found = self._type_die(target)
            if found is not None:
                return found
        return None  # pragma: no cover - missing type

    def _unwrap(self, die):
        guard = 0
        while die is not None and die.tag in _QUALIFIER_TAGS and guard < 64:
            die = self._type_die(die)
            guard += 1
        return die

    def _pointee(self, die):
        die = self._unwrap(die)
        if die is None or die.tag not in _POINTER_TAGS:
            return None
        pointee = self._unwrap(self._type_die(die))
        if pointee is None or pointee.tag not in _STRUCT_TAGS:
            return None
        return pointee

    def _size(self, die):
        if die is None:  # pragma: no cover - defensive
            return None
        key = (id(die.cu), die.offset)
        if key in self._sizes:
            return self._sizes[key]
        self._sizes[key] = None
        size = self._compute_size(die, key)
        self._sizes[key] = size
        return size

    def _compute_size(self, die, key):
        attr = self._attr(die, "DW_AT_byte_size")
        if attr is not None:
            try:
                return int(attr.value)
            except (TypeError, ValueError):  # pragma: no cover - malformed DWARF
                pass
        if die.tag in _POINTER_TAGS:  # pragma: no cover - size is explicit
            return 8
        unwrapped = self._unwrap(die)
        if unwrapped is not None and unwrapped is not die:
            size = self._size(unwrapped)
            if size is not None:
                self._sizes[key] = size
            return size
        if die.tag in _STRUCT_TAGS:  # pragma: no cover - size is explicit
            total = 0
            for _name, offset, type_die, size in self._members_of(die):
                end = offset + (size or self._size(type_die) or 0)
                total = max(total, end)
            return total or None
        if die.tag == _ARRAY_TAG:
            element = self._type_die(die)
            count = self._array_count(die)
            element_size = self._size(element)
            if count is not None and element_size is not None:
                return int(count) * int(element_size)
            return None  # pragma: no cover - flexible array
        if die.tag == "DW_TAG_enumeration_type":
            return self._size(self._type_die(die))
        return None  # pragma: no cover - unknown type

    def _array_count(self, die):
        for child in die.iter_children():
            if child.tag != _SUBRANGE_TAG:  # pragma: no cover - defensive
                continue
            attr = self._attr(child, "DW_AT_count")
            if attr is not None:
                try:
                    return int(attr.value)
                except (TypeError, ValueError):  # pragma: no cover - malformed DWARF
                    pass
            attr = self._attr(child, "DW_AT_upper_bound")
            if attr is not None:
                try:
                    return int(attr.value) + 1
                except (TypeError, ValueError):  # pragma: no cover - malformed DWARF
                    return None
        return None  # pragma: no cover - dimension without bounds

    def _members_of(self, die):
        key = (id(die.cu), die.offset)
        if key in self._members:
            return self._members[key]
        out = []
        self._members[key] = out
        for child in die.iter_children():
            if child.tag == "DW_TAG_inheritance":
                base = self._unwrap(self._type_die(child))
                offset = self._member_offset(child)
                if base is not None and base.tag in _STRUCT_TAGS:
                    for name, sub, type_die, size in self._members_of(base):
                        out.append((name, offset + sub, type_die, size))
                continue
            if child.tag != "DW_TAG_member":
                continue
            offset = self._member_offset(child)
            type_die = self._type_die(child)
            name = self._name(child)
            if not name:
                inner = self._unwrap(type_die)
                if inner is not None and inner.tag in _STRUCT_TAGS:
                    for sub_name, sub, sub_type, size in self._members_of(inner):
                        out.append((sub_name, offset + sub, sub_type, size))
                continue
            out.append((name, offset, type_die, self._size(type_die)))
        out.sort(key=lambda item: item[1])
        resolved = []
        for index, (name, offset, type_die, size) in enumerate(out):
            if size is None:  # pragma: no cover - flexible array/bitfield
                following = next(
                    (item[1] for item in out[index + 1 :] if item[1] > offset), None
                )
                if following is not None:
                    size = following - offset
                else:
                    total = self._size(die)
                    if total is not None and total > offset:
                        size = total - offset
                if size is not None:
                    self._sizes[(id(type_die.cu), type_die.offset)] = size
            resolved.append((name, offset, type_die, size))
        self._members[key] = resolved
        return resolved

    def _member_offset(self, die):
        attr = self._attr(die, "DW_AT_data_member_location")
        if attr is None:
            bits = self._attr(die, "DW_AT_data_bit_offset")
            if bits is not None:
                try:
                    return int(bits.value) // 8
                except (TypeError, ValueError):  # pragma: no cover - malformed DWARF
                    return 0
            return 0
        value = attr.value
        if isinstance(value, int):
            return value
        try:
            ops = self._parser(die.cu).parse_expr(bytes(value))
        except Exception:  # pragma: no cover - malformed DWARF
            return 0
        offset = 0
        for op in ops:
            if op.op_name == "DW_OP_plus_uconst":
                offset += int(op.args[0])
            elif op.op_name.startswith("DW_OP_const"):
                try:
                    offset += int(op.args[0])
                except (IndexError, TypeError, ValueError):  # pragma: no cover
                    continue
        return offset

    # -- locations -------------------------------------------------------

    def _parser(self, cu):
        parser = self._parsers.get(cu.cu_offset)
        if parser is None:
            parser = DWARFExprParser(cu.structs)
            self._parsers[cu.cu_offset] = parser
        return parser

    def _has_location(self, die):
        return self._attr(die, "DW_AT_location") is not None

    def _expressions(self, die, address=None, attr_name="DW_AT_location"):
        attr = self._attr(die, attr_name)
        if attr is None:  # pragma: no cover - defensive
            return []
        try:
            parsed = self._locations.parse_from_attribute(
                attr, die.cu.header.version, die
            )
        except Exception:  # pragma: no cover - malformed DWARF
            if attr.form == "DW_FORM_exprloc":
                return [bytes(attr.value)]
            return []
        if isinstance(parsed, LocationExpr):
            return [parsed.loc_expr]
        out = []
        for entry in parsed:
            if not isinstance(entry, LocationEntry):  # pragma: no cover - views
                continue
            if address is None:  # pragma: no cover - frame/static attributes
                if entry.begin_offset == _BASE_ADDRESS:
                    out.append(entry.loc_expr)
            elif entry.begin_offset == _BASE_ADDRESS or (
                entry.begin_offset <= address < entry.end_offset
            ):
                out.append(entry.loc_expr)
        return out

    def _static_address(self, cu, die):
        if self._relocatable:
            return None
        for expr in self._expressions(die):
            location = self._expression_location(cu, expr)
            if location is not None and location[0] == "addr":
                return int(location[1])
        return None  # pragma: no cover - non-address location

    def _expression_location(self, cu, expr):
        try:
            ops = self._parser(cu).parse_expr(bytes(expr))
        except Exception:  # pragma: no cover - malformed DWARF
            return None
        if len(ops) != 1:  # pragma: no cover - composite expression
            return None
        op = ops[0]
        name = op.op_name
        try:
            if name == "DW_OP_addr":
                return ("addr", int(op.args[0]))
            if name == "DW_OP_addrx":
                return ("addr", int(self._dwarf.get_addr(cu, int(op.args[0]))))
            if name == "DW_OP_regx":  # pragma: no cover - alternate form
                return ("reg", int(op.args[0]), 0)
            if name.startswith("DW_OP_reg"):
                return ("reg", int(name[len("DW_OP_reg") :]), 0)
            if name == "DW_OP_bregx":  # pragma: no cover - alternate form
                return ("reg", int(op.args[0]), int(op.args[1]))
            if name.startswith("DW_OP_breg"):
                return ("reg", int(name[len("DW_OP_breg") :]), int(op.args[0]))
            if name == "DW_OP_fbreg":
                return ("fbreg", int(op.args[0]))
        except (IndexError, TypeError, ValueError):  # pragma: no cover
            return None
        return None  # pragma: no cover - unsupported expression

    def _range(self, cu, die):
        low = self._attr(die, "DW_AT_low_pc")
        high = self._attr(die, "DW_AT_high_pc")
        if low is None or high is None:  # pragma: no cover - declaration
            return None, None
        try:
            lo = int(low.value)
        except (TypeError, ValueError):  # pragma: no cover - unusual form
            return None, None
        try:
            hi = int(high.value)
        except (TypeError, ValueError):  # pragma: no cover - unusual form
            return None, None
        try:
            if describe_form_class(high.form) == "constant":
                hi = lo + hi
        except Exception:  # pragma: no cover - malformed DWARF
            return None, None
        return lo, hi

    # -- resolution ------------------------------------------------------

    def resolve(self, insn):
        try:
            address = int(insn.address)
            size = int(insn.size)
        except Exception:  # pragma: no cover - defensive
            return _FIELD
        operands = self._arch.instruction_operands(insn)
        self._prepare(address, size)
        lva = address - self._bias
        result = _FIELD
        for operand in operands:
            if operand[0] != "mem":
                continue
            _, base, index, displacement, access, ip_relative, _segment = operand
            if index:
                continue
            if ip_relative:
                result = self._global(lva + size + displacement, access)
                continue
            if not base:  # pragma: no cover - absolute addressing
                result = self._global(displacement, access)
                continue
            variable = self._env_variable(base)
            if variable is None:
                function = self._function_at(lva)
                if function is not None:
                    variable = self._register_variable(function, lva, base)
            if variable is None:
                continue
            name, pointee, deref, offset = variable
            if offset:  # pragma: no cover - register+offset pointers
                continue
            field = self._field_in(pointee, displacement, access)
            if field is None:
                continue
            field_name, field_offset, field_size = field
            result = (
                self._join(name, field_name, "->" if deref else "."),
                field_offset,
                field_size,
            )
        self._update_env(insn, lva)
        return result

    # -- lightweight register tracking -----------------------------------

    def reset(self):
        self._env.clear()
        self._env_address = None
        self._env_size = 0
        self._env_function = None

    def _prepare(self, address, size):
        function = self._function_at(address - self._bias)
        sequential = (
            self._env_address is not None
            and address == self._env_address + self._env_size
        )
        if not sequential or function is not self._env_function:
            self._env.clear()
            self._env_function = function
            if function is not None:
                self._seed_env(function, address - self._bias)
        self._env_address = address
        self._env_size = size

    def _seed_env(self, function, address):
        lo, hi, params, _frame = function
        for die, cu, name, pointee, is_param in params:
            if not is_param:  # pragma: no cover - locals are seeded by loads
                continue
            for expr in self._expressions(die, address):
                location = self._expression_location(cu, expr)
                if location is None or location[0] != "reg":
                    continue
                if int(location[2] or 0):  # pragma: no cover - register+offset
                    continue
                register = self._arch.register_name(location[1])
                if register:
                    self._env[register] = (name, pointee, True, 0)

    def _env_variable(self, register):
        return self._env.get(register)

    def _update_env(self, insn, address):
        if self._arch.is_flow(insn):
            self._env.clear()
            return
        register = self._arch.destination_register(insn)
        if register is None:
            return
        self._env.pop(register, None)
        source = self._arch.move_source(insn)
        if source is None:
            return
        if source[0] == "reg":
            origin = source[1]
            if origin in self._env:
                self._env[register] = self._env[origin]
            return
        if source[0] != "mem":
            return
        _, base, index, displacement, _size, _ip, _segment = source
        if index or not base:  # pragma: no cover - indexed/absolute addressing
            return
        function = self._function_at(address)
        if function is None:
            return
        variable = self._stack_variable(function, address, base, displacement)
        if variable is not None:
            self._env[register] = variable

    def _function_at(self, address):
        if not self._functions:  # pragma: no cover - no subprograms
            return None
        index = bisect.bisect_right(self._function_starts, address) - 1
        while index >= 0:
            function = self._functions[index]
            if function[0] <= address < function[1]:
                return function
            index -= 1
        return None

    def _stack_variable(self, function, address, base, displacement):
        frame_offset = self._frame_offset(function, address, base, displacement)
        if frame_offset is None:
            return None
        lo, hi, params, _frame = function
        locals_ = []
        for die, cu, name, pointee, is_param in params:
            for expr in self._expressions(die, address):
                location = self._expression_location(cu, expr)
                if location is None or location[0] != "fbreg":  # pragma: no cover
                    continue
                if int(location[1]) != int(frame_offset):  # pragma: no cover
                    continue
                entry = (name, pointee, True, 0)
                if is_param:
                    return entry
                locals_.append(entry)
        return locals_[0] if locals_ else None

    def _global(self, target, access):
        if not self._globals:  # pragma: no cover - no data symbols
            return _FIELD
        index = bisect.bisect_right(self._global_starts, target) - 1
        while index >= 0 and self._global_max[index] > target:
            lo, hi, name, type_die = self._globals[index]
            if lo <= target < hi:
                field = self._field_in(type_die, target - lo, access)
                if field is None:
                    return _FIELD
                field_name, field_offset, field_size = field
                return self._join(name, field_name, "."), field_offset, field_size
            index -= 1  # pragma: no cover - overlapping globals
        return _FIELD

    def _field_in(self, type_die, offset, access):
        if offset < 0:  # pragma: no cover - defensive
            return None
        return self._walk_type(type_die, offset, access)

    def _walk_type(self, type_die, offset, access):
        die = self._unwrap(type_die)
        if die is None:  # pragma: no cover - defensive
            return None
        if die.tag in _STRUCT_TAGS:
            members = self._members_of(die)
            found = None
            for name, start, member_type, size in members:
                if start > offset:
                    continue
                if size is not None and offset >= start + size:
                    continue
                if found is None or start > found[1]:
                    found = (name, start, member_type, size)
            if found is None:
                return None
            name, start, member_type, size = found
            if offset == start and size is not None:
                if any(
                    other != name and other_start == start and other_size == size
                    for other, other_start, _type, other_size in members
                ):
                    return None  # pragma: no cover - bitfields/unions overlap
                if access and access >= size:
                    return ([name], start, size)
            inner = self._walk_type(member_type, offset - start, access)
            if inner is None:  # pragma: no cover - unsized member
                return ([name], start, size)
            names, sub_offset, sub_size = inner
            return ([name, *names], start + sub_offset, sub_size)
        if die.tag == _ARRAY_TAG:
            element = self._type_die(die)
            element_size = self._size(element)
            if not element_size:  # pragma: no cover - flexible array
                return None
            count = self._array_count(die)
            index = offset // element_size
            if count is not None and index >= int(count):
                return None
            inner = self._walk_type(element, offset % element_size, access)
            if inner is None:  # pragma: no cover - unsized element
                return ([f"[{index}]"], index * element_size, element_size)
            names, sub_offset, sub_size = inner
            return ([f"[{index}]", *names], index * element_size + sub_offset, sub_size)
        size = self._size(die)
        return ([], offset, size) if size is not None else None  # pragma: no cover

    def _register_variable(self, function, address, register):
        lo, hi, params, _frame = function
        return self._match_register(params, address, register)

    def _match_register(self, params, address, register):
        locals_ = []
        for die, cu, name, pointee, is_param in params:
            for expr in self._expressions(die, address):
                location = self._expression_location(cu, expr)
                if location is None or location[0] != "reg":
                    continue
                name_at = self._arch.register_name(location[1])
                if name_at != register:
                    continue
                entry = (name, pointee, True, int(location[2] or 0))
                if is_param:
                    return entry
                locals_.append(entry)
        return locals_[0] if locals_ else None  # pragma: no cover - locals

    @staticmethod
    def _join(base, parts, separator):
        text = str(base)
        first = True
        for part in parts or ():
            if part.startswith("["):
                text += part
                first = False
            else:
                text += separator if first else "."
                text += part
                first = False
        return text


def has_embedded_debug_info(path):
    try:
        with open(path, "rb") as handle:
            elf = ELFFile(handle)
            return any(
                elf.get_section_by_name(name) is not None
                for name in (".debug_info", ".debug_line")
            )
    except Exception:
        return False


def debug_units(project):
    try:
        obj = project.loader.main_object
        units = list(obj.compilation_units or ())
    except Exception:
        return []
    try:
        base = int(getattr(obj, "mapped_base", 0) or 0)
    except (TypeError, ValueError):
        base = 0
    out = []
    for unit in units:
        try:
            path = getattr(unit, "file_path", None) or getattr(unit, "name", None)
        except Exception:
            path = None
        if not path:
            continue
        path = str(path)
        if not os.path.isabs(path):
            try:
                comp_dir = getattr(unit, "comp_dir", None)
            except Exception:
                comp_dir = None
            if comp_dir:
                path = os.path.join(str(comp_dir), path)
        try:
            lo, hi = int(unit.min_addr), int(unit.max_addr)
        except (TypeError, ValueError):
            lo = hi = 0
        if hi <= lo:
            try:
                ranges = [(int(lo), int(hi)) for lo, hi in unit.ranges]
            except Exception:
                ranges = []
            if base:
                ranges = [
                    (lo + base, hi + base) if hi <= base else (lo, hi)
                    for lo, hi in ranges
                ]
            for lo, hi in ranges:
                if hi > lo:
                    out.append((lo, hi, path))
        else:
            out.append((lo, hi, path))
    return sorted(out)


def debug_sources_available(table, addresses):
    paths = set()
    for address in addresses or ():
        try:
            entry = (table or {}).get(int(address))
        except (TypeError, ValueError):
            continue
        if not entry:
            continue
        try:
            paths.add(str(entry[0]))
        except Exception:
            continue
    if not paths:
        return False
    return all(os.path.isfile(path) for path in paths)


def debug_entries(project):
    try:
        table = project.loader.main_object.addr_to_line
    except Exception:
        return {}
    try:
        items = list(table.items())
    except Exception:
        return {}
    units = debug_units(project)
    starts = [lo for lo, _hi, _path in units]
    max_ends = []
    reach = 0
    for _lo, hi, _path in units:
        reach = max(reach, hi)
        max_ends.append(reach)

    def _unit_path(at):
        index = bisect.bisect_right(starts, at) - 1
        while index >= 0 and max_ends[index] > at:
            lo, hi, path = units[index]
            if lo <= at < hi:
                return path
            index -= 1
        return None

    entries_by_addr = {}
    cache = {}
    for addr, entries in items:
        try:
            at = int(addr)
        except Exception:
            continue
        try:
            candidates = sorted(entries, key=lambda entry: int(entry[1]))
        except Exception:
            continue
        picked = candidates[0] if candidates else None
        for candidate in candidates or ():
            text = source_text(candidate[0], candidate[1], cache).strip()
            if text not in ("}", "};"):
                picked = candidate
                break
        if picked is None:
            continue
        try:
            src = _unit_path(at) or str(picked[0])
            num = int(picked[1])
        except Exception:
            continue
        entries_by_addr[at] = (src, num, source_text(src, num, cache))

    out = {}
    previous_return = None
    anchor = None
    for at in sorted(entries_by_addr):
        src, num, text = entries_by_addr[at]
        key = (src, num)
        is_return = bool(_RETURN_LINE.search(text))
        if is_return and previous_return is not None and key != previous_return:
            if anchor is not None:
                out[at] = anchor
                continue
        out[at] = key
        if is_return:
            previous_return = key
            continue
        previous_return = None
        line = text.strip()
        if line and line not in ("}", "};"):
            anchor = key
    return out


def source_lines(path, cache):
    lines = cache.get(path)
    if lines is None:
        try:
            with open(path, encoding="utf-8", errors="ignore") as fh:
                lines = fh.read().splitlines()
        except Exception:
            lines = []
        cache[path] = lines
    return lines or []


def source_text(path, number, cache):
    try:
        num = int(number)
    except Exception:
        return ""
    if num <= 0:
        return ""
    lines = source_lines(path, cache)
    try:
        return lines[num - 1].rstrip()
    except Exception:
        return ""


def source_code(path, number, cache, fallback=""):
    if fallback:
        return str(fallback).rstrip()
    try:
        at = int(number)
    except Exception:
        return ""
    if at <= 0:
        return ""
    lines = source_lines(path, cache)
    try:
        return str(lines[at - 1]).rstrip()
    except Exception:
        return ""


def debug_rows(addresses, table):
    cache = {}
    out = []
    for addr in addresses or ():
        try:
            at = int(addr)
        except Exception:
            out.append(None)
            continue
        entry = (table or {}).get(at)
        if entry is None:
            out.append(None)
            continue
        try:
            src, num = entry
            out.append((str(src), int(num), source_text(src, num, cache)))
        except Exception:
            out.append(None)
    return out
