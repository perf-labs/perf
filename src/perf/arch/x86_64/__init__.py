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
import ctypes
import functools
import importlib
import json
import mmap
import os
import random
import re
import struct
import threading

import capstone
import keystone

__all__ = [
    "COLUMNS",
    "Unrelocatable",
    "UserRegs",
    "align_directive",
    "arg_alias",
    "argument_register",
    "argv_asm",
    "argv_regs",
    "asm_error_hint",
    "asm_features",
    "asm_label_def_regex",
    "asm_labels",
    "asm_name_regex",
    "asm_syntax",
    "assemble",
    "assembler",
    "att_disassembler",
    "block_insns",
    "branch_function",
    "branch_imm_targets",
    "branch_label",
    "branch_stats",
    "branch_target",
    "build_profile_detour",
    "build_profile_detour_raw",
    "build_profile_func_entry",
    "build_profile_func_entry_raw",
    "build_profile_func_exit",
    "cache_levels",
    "call_asm",
    "call_buffered",
    "call_chain_asm",
    "call_native_asm",
    "call_seq_asm",
    "call_seq_nop_asm",
    "canonical_data_reg",
    "canonical_register",
    "cldemote_asm",
    "cond_branch_analysis",
    "contains_call",
    "costs",
    "cpuid_tsc_hz",
    "data_cache_levels",
    "data_reg_keys",
    "data_reload_asm",
    "data_setup_asm",
    "data_tlb_levels",
    "destination_register",
    "detailed_disassembler",
    "detour_patch_len",
    "differential_safe",
    "disassembler",
    "elf_relocation_constants",
    "entry_sp",
    "evict",
    "fill_bytes",
    "flag_part_registers",
    "flag_register",
    "get_ip",
    "get_return",
    "guard_asm",
    "has_cldemote",
    "has_jump_table",
    "has_rip_memory",
    "imm",
    "immediate_refs",
    "immediate_target",
    "instruction_cache_levels",
    "instruction_operands",
    "instruction_tlb_levels",
    "is_asm_source",
    "is_branch",
    "is_branch_mnemonic",
    "is_call",
    "is_control_flow",
    "is_fill_bytes",
    "is_flow",
    "is_immediate_operand",
    "is_jump",
    "is_padding_insn",
    "is_return_mnemonic",
    "is_stopping_mnemonic",
    "is_terminator",
    "is_unconditional_jump",
    "is_vector_register",
    "jump_asm",
    "latency_sink_asm",
    "layout_hazard",
    "loop_asm",
    "map_stack",
    "mem_refs",
    "mem_regs",
    "model_probe_asm",
    "model_reg_asm",
    "mov_assembles",
    "move_source",
    "native_align",
    "nop_asm",
    "nop_bytes",
    "normalize_asm",
    "normalize_cache_spec",
    "optimal_nops",
    "pack_pointer",
    "page_runs",
    "patch_branch",
    "patch_jmp",
    "peephole_function",
    "peephole_stats",
    "per_iter_asm",
    "pick_baselines",
    "preserve_steer_asm",
    "prime_asm",
    "process_stack_top",
    "profile_ring_layout",
    "prune_features",
    "range_call_targets",
    "range_features",
    "range_has_calls",
    "range_jump_targets",
    "range_prune_features",
    "reachable_addresses",
    "read_ip",
    "read_pointer_at",
    "read_thread_pointer",
    "register_name",
    "relative_relocation_type",
    "relocate_code",
    "relocate_code_stretch",
    "relocate_detour_bytes",
    "relocation_kind",
    "remote_mmap",
    "remote_syscall",
    "repeat_safe_blob",
    "repeat_safe_info_blob",
    "repeat_safe_info_range",
    "repeat_safe_range",
    "reset",
    "resolve_mem_cache",
    "restore_values_asm",
    "ret_byte",
    "return_stub_bytes",
    "rip_relative",
    "set_ip",
    "set_stack_pointer",
    "settle_asm",
    "setup_jump_asm",
    "signed_rax",
    "spec",
    "spec_name",
    "stack_pointer",
    "stack_refresh_asm",
    "steer_asm",
    "strip_trailing_nops",
    "timed_guard",
    "timing",
    "timing_regs",
    "tlb_inval_asm",
    "tlb_restore_asm",
    "tlb_restore_call",
    "tsc_reader_bytes",
    "unpack_pointer",
    "used_regs",
    "uses_rdpmc",
    "uses_stack",
    "validate_cache_key",
    "validate_elf",
    "verify_text",
    "wrap_preserve_asm",
    "write_ip",
    "write_pointer_at",
]

COLUMNS = ("latency", "throughput", "uops", "ports")
_MISSING = (float("nan"), float("nan"), float("nan"), None)
_CACHE_VERSION = 2
_OFFLINE = frozenset({"0", "false", "no", "none", "off", "disabled"})
_NATIVE = frozenset({"", "native"})
_DATA_TIERS = ("L1d", "L2", "L3")
_TLB_TIERS = ("TLBd", "TLBi")
_CACHE_TIER_TAGS = {tier: tier for tier in (*_TLB_TIERS, "L1i", *_DATA_TIERS, "DRAM")}
_CACHE_TIERS_BY_KEY = {
    "dcache": _DATA_TIERS,
    "icache": ("L1i",),
    "dtlb": ("TLBd",),
    "itlb": ("TLBi",),
}
_CACHE_TIERS_BY_KEY_TIER = {
    tier: tiers for tiers in _CACHE_TIERS_BY_KEY.values() for tier in tiers
}
_CACHE_TIERS_BY_KEY_TIER["DRAM"] = _DATA_TIERS
_CACHE_CONFIG_LEVELS = {
    "dcache": ("L1", "L2", "L3"),
    "icache": ("L1",),
    "dtlb": ("L1",),
    "itlb": ("L1",),
}
_CACHE_CONFIG_TIERS = {
    "dcache": {"L1": "L1d", "L2": "L2", "L3": "L3"},
    "icache": {"L1": "L1i"},
    "dtlb": {"L1": "TLBd"},
    "itlb": {"L1": "TLBi"},
}
_CACHE_CONFIG_NAMES = frozenset(
    name.lower() for levels in _CACHE_CONFIG_LEVELS.values() for name in levels
)
_ARG_REGS = ["rdi", "rsi", "rdx", "rcx", "r8", "r9"]
_HARNESS_REGS = {
    "r8",
    "r9",
    "r10",
    "r11",
    "r12",
    "r13",
    "r14",
    "r15",
    "rbx",
    "rbp",
    "rsp",
    "rip",
    "esp",
    "ip",
    "flags",
}
_FLAG_WRITERS = {
    "adc",
    "adcx",
    "add",
    "adox",
    "and",
    "bsf",
    "bsr",
    "bt",
    "btc",
    "btr",
    "bts",
    "cmp",
    "cmpxchg",
    "comisd",
    "comiss",
    "dec",
    "imul",
    "inc",
    "lzcnt",
    "mul",
    "neg",
    "or",
    "popcnt",
    "rcl",
    "rcr",
    "rol",
    "ror",
    "sar",
    "sbb",
    "shl",
    "shld",
    "shr",
    "shrd",
    "sub",
    "test",
    "tzcnt",
    "ucomisd",
    "ucomiss",
    "xadd",
    "xor",
}
_ANGR_ARCH_NAME = "AMD64"
_SETUP_BASE = 0x1000000
_ASM_SCRATCH_BASE = 0x4100001000
_STACK_ADDR = 0x7FFF00000000
_STACK_SIZE = 0x100000
_STACK_INIT_WINDOW = 0x400
_PRIME_SCRATCH_REG = "r14"
_SETTLE_PAUSES = 16
_NR_MPROTECT = 10
_PROT_R = 0x1
_PROT_W = 0x2
_PROT_RW = _PROT_R | _PROT_W
_PROT_X = 0x4
_PROT_RX = _PROT_R | _PROT_X
_PROT_RWX = _PROT_R | _PROT_W | _PROT_X
_SUBREG_TO_FULL = {
    "eax": "rax",
    "ax": "rax",
    "al": "rax",
    "ah": "rax",
    "ip": "rip",
    "eip": "rip",
    "ebx": "rbx",
    "bx": "rbx",
    "bl": "rbx",
    "bh": "rbx",
    "ecx": "rcx",
    "cx": "rcx",
    "cl": "rcx",
    "ch": "rcx",
    "edx": "rdx",
    "dx": "rdx",
    "dl": "rdx",
    "dh": "rdx",
    "esi": "rsi",
    "si": "rsi",
    "sil": "rsi",
    "edi": "rdi",
    "di": "rdi",
    "dil": "rdi",
    "ebp": "rbp",
    "bp": "rbp",
    "bpl": "rbp",
    "esp": "rsp",
    "sp": "rsp",
    "spl": "rsp",
    "eflags": "flags",
    "rflags": "flags",
    "r8b": "r8",
    "r9b": "r9",
    "r10b": "r10",
    "r11b": "r11",
    "r12b": "r12",
    "r13b": "r13",
    "r14b": "r14",
    "r15b": "r15",
    "r8d": "r8",
    "r9d": "r9",
    "r10d": "r10",
    "r11d": "r11",
    "r12d": "r12",
    "r13d": "r13",
    "r14d": "r14",
    "r15d": "r15",
    "r8w": "r8",
    "r9w": "r9",
    "r10w": "r10",
    "r11w": "r11",
    "r12w": "r12",
    "r13w": "r13",
    "r14w": "r14",
    "r15w": "r15",
}
_BYTE_REGS = {
    "rax": "al",
    "rcx": "cl",
    "rdx": "dl",
    "rbx": "bl",
    "rsp": "spl",
    "rbp": "bpl",
    "rsi": "sil",
    "rdi": "dil",
    **{f"r{i}": f"r{i}b" for i in range(8, 16)},
}
_SINK_GPRS = frozenset(
    {
        "rax",
        "rcx",
        "rdx",
        "rbx",
        "rbp",
        "rsi",
        "rdi",
        "r8",
        "r9",
        "r10",
        "r11",
        "r12",
        "r13",
        "r14",
        "r15",
    }
)
_REG_PATTERN = re.compile(
    r"\b(r(?:8|9|1[0-5])|rax|rbx|rcx|rdx|rsi|rdi|rbp|rsp|rip|"
    r"eax|ebx|ecx|edx|esi|edi|ebp|esp|eip|"
    r"ax|bx|cx|dx|si|di|bp|sp|"
    r"al|bl|cl|dl|sil|dil|bpl|spl|r8b|r9b|r10b|r11b|r12b|r13b|r14b|r15b|"
    r"ah|bh|ch|dh|"
    r"r8d|r9d|r10d|r11d|r12d|r13d|r14d|r15d|"
    r"r8w|r9w|r10w|r11w|r12w|r13w|r14w|r15w|"
    r"flags|eflags|rflags)\b",
    re.IGNORECASE,
)
_CALLEE_SAVED_BASELINES = ["rbx", "rbp", "r12", "r13", "r14", "r15"]
_BASELINE_REGS = ["rbx", "rbp", "r12", "r13", "r14", "r15", "r11"]
_REG_CODES = {
    "rax": (0, False),
    "rcx": (1, False),
    "rdx": (2, False),
    "rbx": (3, False),
    "rsp": (4, False),
    "rbp": (5, False),
    "rsi": (6, False),
    "rdi": (7, False),
    "r8": (0, True),
    "r9": (1, True),
    "r10": (2, True),
    "r11": (3, True),
    "r12": (4, True),
    "r13": (5, True),
    "r14": (6, True),
    "r15": (7, True),
    "eax": (0, False),
    "ecx": (1, False),
    "edx": (2, False),
    "ebx": (3, False),
    "esp": (4, False),
    "ebp": (5, False),
    "esi": (6, False),
    "edi": (7, False),
    "r8d": (0, True),
    "r9d": (1, True),
    "r10d": (2, True),
    "r11d": (3, True),
    "r12d": (4, True),
    "r13d": (5, True),
    "r14d": (6, True),
    "r15d": (7, True),
    "r8w": (0, True),
    "r9w": (1, True),
    "r10w": (2, True),
    "r11w": (3, True),
    "r12w": (4, True),
    "r13w": (5, True),
    "r14w": (6, True),
    "r15w": (7, True),
}
_MEMORY_SHORTCUTS = {
    "hot": {"L1d": 100, "L2": 0, "L3": 0},
    "warm": {"L1d": 0, "L2": 100, "L3": 0},
    "cool": {"L1d": 0, "L2": 0, "L3": 100},
    "cold": {"L1d": 0, "L2": 0, "L3": 0},
}
_TIER_SHORTCUTS = {
    "hot": {"L1i": 100, "TLBd": 100, "TLBi": 100},
    "warm": {"L1i": 0, "TLBd": 0, "TLBi": 0},
    "cool": {"L1i": 0, "TLBd": 0, "TLBi": 0},
    "cold": {"L1i": 0, "TLBd": 0, "TLBi": 0},
}
_BENCH = {
    "latency": r"""
        push rbx
        push rbp
        push r12
        push r13
        push r14
        push r15
        sub rsp, 0x8
        mov r8, [rdi]
        mov r9, [rdi + 0x8]
        mov r10, [rdi + 0x10]
        xor edi, edi
        {setup}
    .perfloop:
        {data}
        {stack_refresh}
        {t0}
        {data2}
        {code}
        {t1}
        dec r8
        jnz .perfloop
        {tlb}
        {teardown}
        add rsp, 0x8
        pop r15
        pop r14
        pop r13
        pop r12
        pop rbp
        pop rbx
        ret
    """,
    "throughput": r"""
        push rbx
        push rbp
        push r12
        push r13
        push r14
        push r15
        sub rsp, 0x8
        mov r8, [rdi]
        mov r9, [rdi + 0x8]
        mov r10, [rdi + 0x10]
        xor edi, edi
        {setup}
        {data}
        {t0}
        {data2}
    .perfloop:
        {data_iter}
        {code}
        dec r8
        jnz .perfloop
        {t1}
        {tlb}
        {teardown}
        add rsp, 0x8
        pop r15
        pop r14
        pop r13
        pop r12
        pop rbp
        pop rbx
        ret
    """,
}
_USER_REGS_FIELDS = (
    "r15",
    "r14",
    "r13",
    "r12",
    "rbp",
    "rbx",
    "r11",
    "r10",
    "r9",
    "r8",
    "rax",
    "rcx",
    "rdx",
    "rsi",
    "rdi",
    "orig_rax",
    "rip",
    "cs",
    "eflags",
    "rsp",
    "ss",
    "fs_base",
    "gs_base",
    "ds",
    "es",
    "fs",
    "gs",
)


class UserRegs(ctypes.Structure):
    _fields_ = [(n, ctypes.c_ulonglong) for n in _USER_REGS_FIELDS]


_TRACK_SLOT_EVENTS_OFF = 16
_TRACK_SLOT_SEQ_OFF = 8
_TRACK_SLOT_TID_OFF = 4
_TRACK_SLOT_ID_OFF = 0
_TRACK_RING_DATA_OFF = 64
_TRACK_RING_HEAD_OFF = 8
_TRACK_RING_HDR_SIZE = 64
_TRACK_RING_MAGIC = 0x5045524654524B00
_RED_ZONE = 128
_SHADOW_NSTACKS = 64
_SHADOW_MASK = _SHADOW_NSTACKS - 1
_SHADOW_DEPTH = 1024
_JMP_OP = 0xE9
_PATCH_SIZE = 5
_NR_PERF_EVENT_OPEN = 298
_NR_MMAP = 9
_NR_SET_MEMPOLICY = 238
_NR_GET_MEMPOLICY = 239
_PTRACE_GETREGS = 12
_PTRACE_SETREGS = 13
_IP_REGISTER = "rip"
_FLAGS_REGISTER = "eflags"
_FLAG_PART_REGISTERS = ("cc_dep1", "cc_dep2", "cc_ndep")
_THREAD_POINTER_REGISTER = "fs_base"
_SYSCALL_NR_REGISTER = "rax"
_RETURN_REGISTER = "rax"
_SYSCALL_ARG_REGS = ("rdi", "rsi", "rdx", "r10", "r8", "r9")
_TLS_TID_OFF_DEFAULT = 0x2D0
_ELF_MACHINE = "EM_X86_64"
_ELF_CLASS = "ELFCLASS64"
_ELF_ARCH_LABEL = "64-bit x86-64"
_RELATIVE_FIXUP_KEY = "rip"
_RELATIVE_FIXUP_LABEL = "RIP-relative"
_RDPMC_SYSFS_PATH = "/sys/devices/*/rdpmc"
_ASM_EXAMPLE = "mov eax, 42"
_SHORT_ASM_EXAMPLE = "rdtsc"
_ASM_SOURCE_SUFFIXES = (".s", ".asm")
_ASM_INTEL_COLUMN = "assembly-intel"
_ASM_ATT_COLUMN = "assembly-att"
_ASM_SYNTAX_HEADERS = {
    "assembly-intel": ".intel_syntax",
    "assembly-att": ".att_syntax",
}
_ASM_HEADER_COLUMNS = {
    ".intel_syntax": "assembly-intel",
    ".att_syntax": "assembly-att",
}
_ASM_NAME_PATTERN = re.compile(r"[.\w$@]+")
_ASM_LABEL_PATTERN = re.compile(r"^([.\w$@]+):", re.M)
_ASM_LABEL_DEF = re.compile(r"(?m)(?:^|;)\s*([A-Za-z_.$][\w.$]*)\s*:")
_INT3_OP = b"\xcc"
_SYSCALL_OP = b"\x0f\x05"
_NOP_OP = b"\x90"
_RET_OP = b"\xc3"
_SYSCALL_TRAP_TAIL = b"\x90" * 5
_SYSCALL_TRAP_SIZE = 8
_TSC_READER_ASM = "rdtsc\nshl rdx, 32\nor rax, rdx\nret"
_CPUID_TSC_CODE = (
    b"\x53\x89\xf8\x0f\xa2\x89\x06\x89\x5e\x04\x89\x4e\x08\x89\x56\x0c\x5b\xc3"
)
_HARNESS_LOOP_REGS = ["r8", "r9", "r10"]
_HARNESS_RESERVED_REGS = ("r8", "r9", "r10", "rsp", "rip", "flags")
_TLB_SAVE = ("push rax", "push rdi", "push rsi", "push rdx", "push rcx", "push r11")
_TLB_RESTORE = ("pop r11", "pop rcx", "pop rdx", "pop rsi", "pop rdi", "pop rax")
_TLB_MERGE_GAP = 64
_ARGV_SCRATCH = "r11"
_ARGV_REGS = ("rdi", "rsi", "rdx")
_TLB_RUN_PAGES = 512
_R_X86_64_64 = 1
_R_X86_64_COPY = 5
_R_X86_64_GLOB_DAT = 6
_R_X86_64_JUMP_SLOT = 7
_R_X86_64_RELATIVE = 8
_R_X86_64_IRELATIVE = 37
_POINTER_SIZE = 8
_ADDR_MASK = 0xFFFFFFFFFFFFFFFF
_FILL_BYTE = 0xCC
_PADDING_BYTES = frozenset({0x00, 0x0F, 0x1F, 0x2E, 0x66, 0x90, 0xCC})
_BRANCH_REACH = 2**31
_STACK_ENTRY_ALIGN = 16
_NATIVE_ALIGN = {"stack": _STACK_ENTRY_ALIGN, "code": 16}
_ABS_MOV_OPCODES = (b"\xa0", b"\xa1", b"\xa2", b"\xa3")
_INSTRUCTION_PREFIXES = frozenset(
    (0x26, 0x2E, 0x36, 0x3E, 0x64, 0x65, 0x66, 0x67, 0xF0, 0xF2, 0xF3)
)
_NATIVE_ARG_SCRATCH = (
    "xor eax, eax",
    "xor ecx, ecx",
    "xor edx, edx",
    "xor esi, esi",
    "xor edi, edi",
    "xor r8d, r8d",
    "xor r9d, r9d",
)
_NOP_PATTERNS = {
    1: bytes([0x90]),
    2: bytes([0x66, 0x90]),
    3: bytes([0x0F, 0x1F, 0x00]),
    4: bytes([0x0F, 0x1F, 0x40, 0x00]),
    5: bytes([0x0F, 0x1F, 0x44, 0x00, 0x00]),
    6: bytes([0x66, 0x0F, 0x1F, 0x44, 0x00, 0x00]),
    7: bytes([0x0F, 0x1F, 0x80, 0x00, 0x00, 0x00, 0x00]),
    8: bytes([0x0F, 0x1F, 0x84, 0x00, 0x00, 0x00, 0x00, 0x00]),
    9: bytes([0x66, 0x0F, 0x1F, 0x84, 0x00, 0x00, 0x00, 0x00, 0x00]),
}
_MAX_NOP = max(_NOP_PATTERNS)
_TERMINATOR_MNEMONICS = frozenset(
    {"ret", "retf", "retq", "iret", "iretq", "hlt", "ud1", "ud2", "int3"}
)
_FALLTHROUGH_TERMINATORS = frozenset(
    {"ret", "retf", "retq", "iret", "iretq", "jmp", "ljmp", "hlt", "ud1", "ud2"}
)
_PEEPHOLE_STAT_KEYS = (
    "mov_self",
    "movabs",
    "nop_norm",
    "lea_self",
    "xchg_self",
    "shift_zero",
    "push_pop",
)
_BRANCH_STAT_KEYS = ("jmp_next", "jcc_next", "jmp_fold", "jcc_fold", "jcc_invert")
_ASM_CALL = re.compile(r"(?<![\w.])call(?:q|l|w)?(?![\w.])", re.I)
_STATEFUL_MNEMONICS = frozenset(
    {
        "call",
        "callq",
        "cmps",
        "cmpsb",
        "cmpsd",
        "cmpsq",
        "cmpsw",
        "cpuid",
        "div",
        "enter",
        "hlt",
        "idiv",
        "in",
        "ins",
        "insb",
        "insd",
        "insw",
        "int",
        "int1",
        "int3",
        "into",
        "iret",
        "iretd",
        "iretq",
        "leave",
        "lods",
        "lodsb",
        "lodsd",
        "lodsq",
        "lodsw",
        "loop",
        "loope",
        "loopne",
        "movs",
        "movsb",
        "movsq",
        "movsw",
        "out",
        "outs",
        "outsb",
        "outsd",
        "outsw",
        "pop",
        "popf",
        "popfd",
        "popfq",
        "push",
        "pushf",
        "pushfd",
        "pushfq",
        "rdpmc",
        "rdrand",
        "rdseed",
        "rdtsc",
        "rdtscp",
        "ret",
        "retf",
        "retn",
        "retq",
        "scas",
        "scasb",
        "scasd",
        "scasq",
        "scasw",
        "stos",
        "stosb",
        "stosd",
        "stosq",
        "stosw",
        "syscall",
        "sysenter",
        "sysexit",
        "sysexitq",
        "sysret",
        "sysretq",
        "xlat",
        "xlatb",
    }
)
_NON_MEMORY_STATEFUL_MNEMONICS = frozenset(
    {
        "cpuid",
        "div",
        "hlt",
        "idiv",
        "in",
        "loop",
        "loope",
        "loopne",
        "out",
        "rdpmc",
        "rdrand",
        "rdseed",
        "rdtsc",
        "rdtscp",
    }
)
_STACK_ONLY_MNEMONICS = frozenset(
    {
        "enter",
        "iret",
        "iretd",
        "iretq",
        "leave",
        "pop",
        "popf",
        "popfd",
        "popfq",
        "push",
        "pushf",
        "pushfd",
        "pushfq",
        "ret",
        "retf",
        "retn",
        "retq",
    }
)
_IMPLICIT_MEMORY_MNEMONICS = frozenset(
    {
        "clzero",
        "cmps",
        "cmpsb",
        "cmpsq",
        "cmpsw",
        "encls",
        "enclu",
        "enclv",
        "enqcmd",
        "enqcmds",
        "getsec",
        "ins",
        "insb",
        "insd",
        "insw",
        "lods",
        "lodsb",
        "lodsd",
        "lodsq",
        "lodsw",
        "maskmovdqu",
        "maskmovq",
        "monitor",
        "monitorx",
        "movdir64b",
        "movs",
        "movsb",
        "movsq",
        "movsw",
        "outs",
        "outsb",
        "outsd",
        "outsw",
        "scas",
        "scasb",
        "scasd",
        "scasq",
        "scasw",
        "stos",
        "stosb",
        "stosd",
        "stosq",
        "stosw",
        "umonitor",
        "vmaskmovdqu",
        "vmload",
        "vmrun",
        "vmsave",
        "xlat",
        "xlatb",
    }
)
_MEMORY_FREE_OPERAND_MNEMONICS = frozenset({"lea", "nop"})
_ASSEMBLER_LOCAL = threading.local()
_DISASSEMBLER_LOCAL = threading.local()
_ATT_DISASSEMBLER_LOCAL = threading.local()
_ASM_COMMENT = re.compile(r"/\*.*?\*/|//[^\n]*|#[^\n]*", re.S)
_ASM_SEMI_NL = re.compile(r"[;\n]")
_STEER_PRESERVE_REGS = ("rax", "r12")


def _thread_tool(local, factory):
    tool = getattr(local, "tool", None)
    if tool is None:
        tool = factory()
        local.tool = tool
    return tool


def _make_assembler():
    return keystone.Ks(keystone.KS_ARCH_X86, keystone.KS_MODE_64)


def _make_disassembler(syntax=None):
    tool = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_64)
    if syntax is not None:
        tool.syntax = syntax
    tool.detail = True
    return tool


def tlb_inval_asm(page, pages=1, prot=_PROT_RW, prologue=True, toggle=True):
    return _mprotect_asm(page, pages, prot, toggle, prologue)


def tlb_restore_call(page, pages=1, prologue=True):
    return _mprotect_asm(page, pages, _PROT_RWX, False, prologue)


def assembler():
    return _thread_tool(_ASSEMBLER_LOCAL, _make_assembler)


def disassembler():
    return _thread_tool(_DISASSEMBLER_LOCAL, _make_disassembler)


def att_disassembler():
    return _thread_tool(
        _ATT_DISASSEMBLER_LOCAL,
        lambda: _make_disassembler(capstone.CS_OPT_SYNTAX_ATT),
    )


_INTEL_MODELS = {
    0x1A: "NHM",
    0x1E: "NHM",
    0x1F: "NHM",
    0x2E: "NHM",
    0x25: "WSM",
    0x2C: "WSM",
    0x2F: "WSM",
    0x2A: "SNB",
    0x2D: "SNB",
    0x3A: "IVB",
    0x3E: "IVB",
    0x3C: "HSW",
    0x3F: "HSW",
    0x45: "HSW",
    0x46: "HSW",
    0x3D: "BDW",
    0x47: "BDW",
    0x4F: "BDW",
    0x56: "BDW",
    0x4E: "SKL",
    0x5E: "SKL",
    0x8E: "KBL",
    0x9E: "CFL",
    0xA5: "CFL",
    0xA6: "CFL",
    0x66: "CNL",
    0x7D: "ICL",
    0x7E: "ICL",
    0x6A: "ICL",
    0x6C: "ICL",
    0x8A: "TGL",
    0x8B: "TGL",
    0x8C: "TGL",
    0x8D: "TGL",
    0x97: "ADL-P",
    0x9A: "ADL-P",
    0x99: "ADL-E",
    0x9B: "ADL-E",
    0xB7: "ADL-P",
    0xBA: "ADL-P",
    0xBF: "ADL-P",
    0xA7: "RKL",
    0xAA: "MTL-P",
    0xAC: "MTL-E",
    0xC6: "ARL-P",
    0xC7: "ARL-P",
    0x8F: "EMR",
    0xCF: "EMR",
    0xAD: "EMR",
    0xAE: "EMR",
    0x1C: "BNL",
    0x26: "BNL",
    0x27: "AMT",
    0x35: "AMT",
    0x36: "AMT",
    0x37: "AMT",
    0x4A: "AMT",
    0x4C: "AMT",
    0x4D: "AMT",
    0x5A: "AMT",
    0x5D: "AMT",
    0x5C: "GLM",
    0x5F: "GLM",
    0x7A: "GLP",
    0x86: "TRM",
    0x96: "TRM",
    0x9C: "TRM",
}

_BRANDS = (
    ("arrow lake", "ARL-P"),
    ("meteor lake", "MTL-P"),
    ("raptor lake", "ADL-P"),
    ("alder lake", "ADL-P"),
    ("rocket lake", "RKL"),
    ("tiger lake", "TGL"),
    ("ice lake", "ICL"),
    ("cannon lake", "CNL"),
    ("comet lake", "CFL"),
    ("coffee lake", "CFL"),
    ("whiskey lake", "KBL"),
    ("kaby lake", "KBL"),
    ("cascade lake", "CLX"),
    ("skylake", "SKL"),
    ("broadwell", "BDW"),
    ("haswell", "HSW"),
    ("ivy bridge", "IVB"),
    ("sandy bridge", "SNB"),
    ("westmere", "WSM"),
    ("nehalem", "NHM"),
    ("goldmont plus", "GLP"),
    ("goldmont", "GLM"),
    ("tremont", "TRM"),
    ("silvermont", "AMT"),
    ("airmont", "AMT"),
    ("bonnell", "BNL"),
    ("emerald rapids", "EMR"),
    ("sapphire rapids", "EMR"),
    ("ryzen ai", "ZEN5"),
    ("zen 6", "ZEN6"),
    ("zen 5", "ZEN5"),
    ("zen 4", "ZEN4"),
    ("zen 3", "ZEN3"),
    ("zen 2", "ZEN2"),
    ("zen+", "ZEN+"),
)


def _arch_key(value):
    return re.sub(r"[\s_-]+", "", str(value).strip().lower())


def _arch_aliases():
    aliases = {}
    for needle, target in _BRANDS:
        aliases.setdefault(_arch_key(needle), target)
    for target in (
        *_INTEL_MODELS.values(),
        *(target for _, target in _BRANDS),
        "ZEN",
    ):
        aliases.setdefault(_arch_key(target), target)
    return aliases


_ARCH_ALIASES = _arch_aliases()


_COND = {
    "a": "NBE",
    "ae": "NB",
    "b": "B",
    "be": "BE",
    "c": "B",
    "e": "Z",
    "g": "NLE",
    "ge": "NL",
    "l": "L",
    "le": "LE",
    "na": "BE",
    "nae": "B",
    "nb": "NB",
    "nbe": "NBE",
    "nc": "NB",
    "ne": "NZ",
    "ng": "LE",
    "nge": "L",
    "nl": "NL",
    "nle": "NLE",
    "no": "NO",
    "np": "NP",
    "ns": "NS",
    "nz": "NZ",
    "o": "O",
    "p": "P",
    "pe": "P",
    "po": "NP",
    "s": "S",
    "z": "Z",
}

_ALIASES = {
    "loopnz": "LOOPNE",
    "loopz": "LOOPE",
    "movabs": "MOV",
    "ret": "RET",
    "retf": "RETFQ",
    "sal": "SHL",
}
_PREFIXES = frozenset(
    {"lock", "rep", "repe", "repz", "repne", "repnz", "data16", "bnd", "notrack"}
)
_PREFIX_NAMES = {
    "lock": "LOCK",
    "rep": "REPE",
    "repe": "REPE",
    "repz": "REPE",
    "repne": "REPNE",
    "repnz": "REPNE",
}
_SEGMENTS = frozenset({"CS", "DS", "ES", "FS", "GS", "SS"})
_VECTOR_CLASSES = (
    ("XMM", "xmm"),
    ("YMM", "ymm"),
    ("ZMM", "zmm"),
    ("TMM", "tile"),
    ("BND", "bnd"),
    ("ST", "x87"),
    ("MM", "mmx"),
    ("K", "mask"),
)


def reset():
    _parse.cache_clear()


def costs(insns, target=None):
    try:
        items = list(insns)
    except TypeError:
        return []
    model = _model(target)
    if not model:
        return [_MISSING] * len(items)
    out = []
    for insn in items:
        try:
            hit = _lookup(model, insn)
        except Exception:  # pragma: no cover - defensive
            hit = None
        out.append(hit or _MISSING)
    return out


_TARGET_TO_ETC = {
    "hsw": "haswell",
    "bdw": "broadwell",
    "skl": "skylake",
    "kbl": "skylake",
    "cfl": "skylake",
    "clx": "cascadelake",
    "cnl": "icelake",
    "icl": "icelake",
    "tgl": "tigerlake",
    "rkl": "rocketlake",
    "adl-p": "alderlake",
    "adl-e": "gracemont",
    "mtl-p": "meteorlake",
    "mtl-e": "meteorlake",
    "arl-p": "arrowlake",
    "arl-e": "arrowlake",
    "lnl": "lunarlake",
    "ptl": "pantherlake",
    "nvl": "novalake",
    "emr": "emeraldrapids",
    "spr": "sapphirerapids",
    "gnr": "graniterapids",
    "srf": "sierraforest",
    "gdr": "grandridge",
    "cwf": "clearwaterforest",
    "dmr": "diamondrapids",
    "znver1": "zen1",
    "zen": "zen1",
    "zen+": "zen2",
    "znver2": "zen2",
    "znver3": "zen3",
    "znver4": "zen4",
    "znver5": "zen5",
    "znver6": "zen6",
    "zen1": "zen1",
    "zen2": "zen2",
    "zen3": "zen3",
    "zen4": "zen4",
    "zen5": "zen5",
    "zen6": "zen6",
    "trm": "tremont",
    "glm": "goldmont",
    "glp": "goldmont_plus",
    "haswell": "haswell",
    "broadwell": "broadwell",
    "skylake": "skylake",
    "skylake-avx512": "skylake_avx512",
    "skylake_avx512": "skylake_avx512",
    "cascadelake": "cascadelake",
    "icelake-client": "icelake",
    "icelake-server": "icelake",
    "icelake": "icelake",
    "tigerlake": "tigerlake",
    "rocketlake": "rocketlake",
    "alderlake": "alderlake",
    "gracemont": "gracemont",
    "meteorlake": "meteorlake",
    "arrowlake": "arrowlake",
    "lunarlake": "lunarlake",
    "pantherlake": "pantherlake",
    "novalake": "novalake",
    "sapphirerapids": "sapphirerapids",
    "emeraldrapids": "emeraldrapids",
    "graniterapids": "graniterapids",
    "sierraforest": "sierraforest",
    "grandridge": "grandridge",
    "clearwaterforest": "clearwaterforest",
    "diamondrapids": "diamondrapids",
    "tremont": "tremont",
    "goldmont": "goldmont",
    "goldmont-plus": "goldmont_plus",
    "goldmont_plus": "goldmont_plus",
}


_PROC_CPUINFO_MAP = {
    "vendor_id": "vendor_id_raw",
    "model name": "brand_raw",
    "cpu family": "family",
    "model": "model",
    "stepping": "stepping",
}


@functools.cache
def _proc_cpuinfo():
    info = {}
    try:
        with open("/proc/cpuinfo", encoding="utf-8") as source:
            for line in source:
                key, separator, value = line.partition(":")
                if not separator:
                    if info:
                        break
                    continue
                name = _PROC_CPUINFO_MAP.get(key.strip().lower())
                if name is None or name in info:
                    continue
                info[name] = value.strip()
    except OSError:
        return {}
    for key in ("family", "model", "stepping"):
        info[key] = _int(info.get(key))
    return info


@functools.cache
@functools.cache
def _cpu_info():
    return _proc_cpuinfo()


def _target_arch(target=None):
    if target is not None:
        text = str(target).strip()
        lowered = text.lower()
        if lowered in _OFFLINE:
            return None
        if lowered not in _NATIVE:
            return _ARCH_ALIASES.get(_arch_key(text), text)
    try:
        info = _cpu_info() or {}
    except Exception:  # pragma: no cover - defensive
        return None
    brand = str(info.get("brand_raw") or info.get("brand") or "").lower()
    vendor = str(info.get("vendor_id_raw") or info.get("vendor") or "").lower()
    family = _int(info.get("family"))
    model = _int(info.get("model"))
    stepping = _int(info.get("stepping"))
    if "intel" in vendor or "intel" in brand:
        if family == 6 and model == 0x55:
            return "CLX" if stepping and stepping >= 6 else "skylake_avx512"
        if family == 6 and model in _INTEL_MODELS:
            return _INTEL_MODELS[model]
    elif "amd" in vendor or "amd" in brand:
        result = _amd_arch(family, model)
        if result:
            return result
    for needle, arch_name in _BRANDS:
        if needle in brand:
            return arch_name
    return None


def _amd_arch(family, model):
    if family is None or model is None:
        return None
    if family == 0x1A:
        return "ZEN5"
    if family == 0x19:
        return "ZEN4" if model >= 0x60 else "ZEN3"
    if family == 0x17:
        if model in (0x08, 0x18, 0x20):
            return "ZEN+"
        return "ZEN2" if model >= 0x30 else "ZEN"
    return None


def _int(value):
    try:
        return int(str(value), 0)
    except (TypeError, ValueError):
        return None


def _configs_dir():
    return importlib.import_module("perf.arch").configs_dir()


def _arch_file(name):
    root = _configs_dir()
    p = root / "x86_64" / f"{name}.json"
    return p if p.is_file() else None


def _resolve_target_name(target=None):
    if target is not None:
        text = str(target).strip()
        lowered = text.lower()
        if lowered in _OFFLINE:
            return None
        key = lowered.replace(" ", "").replace("_", "-")
        if key in _TARGET_TO_ETC:
            return _TARGET_TO_ETC[key]
        key2 = lowered.replace("-", "_")
        if key2 in _TARGET_TO_ETC:
            return _TARGET_TO_ETC[key2]
        if lowered not in _NATIVE:
            alias = _ARCH_ALIASES.get(_arch_key(text), text)
            akey = str(alias).strip().lower()
            if akey in _TARGET_TO_ETC:
                return _TARGET_TO_ETC[akey]
            akey2 = akey.replace("-", "_").replace(" ", "")
            if akey2 in _TARGET_TO_ETC:
                return _TARGET_TO_ETC[akey2]
            if _arch_file(key2):
                return key2
            return None
    try:
        info = _cpu_info() or {}
    except Exception:  # pragma: no cover - defensive
        return None
    brand = str(info.get("brand_raw") or info.get("brand") or "").lower()
    vendor = str(info.get("vendor_id_raw") or info.get("vendor") or "").lower()
    family = _int(info.get("family"))
    model = _int(info.get("model"))
    stepping = _int(info.get("stepping"))
    arch_name = None
    if "intel" in vendor or "intel" in brand:
        if family == 6 and model == 0x55:
            arch_name = "CLX" if stepping and stepping >= 6 else "skylake_avx512"
        elif family == 6 and model in _INTEL_MODELS:
            arch_name = _INTEL_MODELS[model]
    elif "amd" in vendor or "amd" in brand:
        arch_name = _amd_arch(family, model)
    if arch_name is None:
        for needle, name in _BRANDS:
            if needle in brand:
                arch_name = name
                break
    if arch_name is None:
        return None
    key = str(arch_name).strip().lower()
    return _TARGET_TO_ETC.get(key) or _TARGET_TO_ETC.get(
        key.replace("-", "_").replace(" ", "")
    )


def spec_name(target=None):
    return _resolve_target_name(target)


def spec(target=None):
    name = _resolve_target_name(target)
    if not name:
        return None
    path = _arch_file(name)
    if not path:
        return None
    try:
        with open(path, "rb") as source:
            data = json.loads(source.read())
    except (OSError, TypeError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _model(target=None):
    name = _resolve_target_name(target)
    if not name:
        return None
    path = _arch_file(name)
    if not path:
        return None
    try:
        return _parse(path.as_posix(), name)
    except Exception:  # pragma: no cover - defensive
        return None


def _load_measurements(path):
    try:
        with open(path, "rb") as source:
            data = json.loads(source.read())
    except (OSError, TypeError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    meas = data.get("metrics")
    if meas is None:
        meas = data.get("measurements")
    if not isinstance(meas, dict):
        return None
    forms = {}
    for insn_name, entry in meas.items():
        key = _name(insn_name).lower()
        if not key:
            continue
        bucket = forms.setdefault(key, [])
        if isinstance(entry, list):
            for e in entry:
                if not isinstance(e, dict):
                    continue
                if "operands" in e:
                    pat = _pattern_from_form(e)
                    lat = e.get("latency_cycles")
                    tp = e.get("throughput")
                    uops = e.get("uops")
                    cost = [
                        _float(lat) if lat is not None else float("nan"),
                        _float(tp) if tp is not None else float("nan"),
                        _float(uops) if uops is not None else float("nan"),
                        _ports(e.get("ports")),
                    ]
                    bucket.append([pat, cost, 0])
                else:
                    bucket.append([_pattern_from_entry(e), _cost_from_entry(e), 0])
        elif isinstance(entry, dict):
            reg = _cost_from_compact(entry, mem=False)
            if reg is not None:
                bucket.append([[], reg, 0])
            mem = _cost_from_compact(entry, mem=True)
            if mem is not None:
                bucket.append([["__mem__"], mem, 0])
    return forms or None


@functools.cache
def _parse(path, name):
    _ = name
    return _load_measurements(path)


def _name(value):
    return " ".join(
        token
        for token in str(value or "").split()
        if not (token.startswith("{") and token.endswith("}"))
    )


def _pattern_from_form(entry):
    ops = entry.get("operands") or []
    width = entry.get("width")
    try:
        width = int(width) if width is not None else 0
    except (TypeError, ValueError):
        width = 0
    pattern = []
    for t in ops:
        kind = str(t or "").lower()
        if kind == "flags":
            continue
        if kind in ("relbr", "absbr"):
            kind = "imm"
        elif kind == "agen":
            kind = "mem"
        pattern.append([kind, width, ""])
    return pattern


def _pattern_from_entry(entry):
    pattern = []
    for operand in entry.get("ops") or entry.get("operands") or ():
        if not isinstance(operand, dict):
            continue
        if operand.get("implicit") or operand.get("suppressed"):
            continue
        kind = str(operand.get("t") or operand.get("type") or "").lower()
        if kind == "flags":
            continue
        if kind in ("relbr", "absbr"):
            kind = "imm"
        elif kind == "agen":
            kind = "mem"
        width = _int(operand.get("w") if "w" in operand else operand.get("width")) or 0
        reg = ""
        if kind == "reg":
            reg = str(operand.get("reg") or "").lower()
        pattern.append([kind, width, reg])
    return pattern


def _reg_class(value):
    first = (value or "").split(",", maxsplit=1)[0].strip().upper()
    if not first:
        return ""
    for prefix, cls in _VECTOR_CLASSES:
        if first.startswith(prefix):
            return cls
    if first in _SEGMENTS:
        return "seg"
    if first.startswith(("CR", "DR")):
        return first[:2].lower()
    return "gpr"


def _ports(value):
    if not value:
        return None
    if isinstance(value, (list, tuple)):
        ports = []
        for v in value:
            try:
                ports.append(int(v))
            except (TypeError, ValueError):
                pass
        return sorted(set(ports)) or None
    ports = set()
    for part in str(value).split("+"):
        part = part.strip()
        if "*" in part:
            part = part.split("*", 1)[1]
        if part.upper().startswith("FP"):
            part = part[2:]
        elif part[:1].lower() == "p":
            part = part[1:]
        for ch in part:
            if ch.isdigit():
                ports.add(int(ch))
            elif ch.isalpha() and ch.upper() != "P":
                ports.add(ord(ch.upper()) - ord("A") + 10)
    return sorted(ports) or None


def _cost_from_entry(entry):
    lat = entry.get("lat")
    if lat is None:
        lat = entry.get("latency")
        if isinstance(lat, dict):
            lat = lat.get("min_cycles", lat.get("max_cycles"))
    tp = entry.get("tp")
    if tp is None:
        t = entry.get("throughput")
        if isinstance(t, dict):
            tp = t.get("TP_unrolled", t.get("TP_loop", t.get("TP_ports")))
        else:
            tp = t
    uops = entry.get("uops")
    if uops is None:
        t = entry.get("throughput")
        if isinstance(t, dict):
            uops = t.get("uops")
    ports = entry.get("ports")
    return [
        _float(lat) if lat is not None else float("nan"),
        _float(tp) if tp is not None else float("nan"),
        _float(uops) if uops is not None else float("nan"),
        _ports(ports),
    ]


def _cost_from_compact(entry, mem=False):
    lat = None
    tp = None
    if mem:
        lc = entry.get("latency_cycles")
        if isinstance(lc, list):
            lat = lc[1] if len(lc) > 1 else None
        else:
            lat = entry.get("latency_mem_cycles")
            if lat is None:
                lat = entry.get("latency_mem")
        th = entry.get("throughput")
        if isinstance(th, list):
            tp = th[1] if len(th) > 1 else None
        else:
            tp = entry.get("throughput_mem")
    else:
        lc = entry.get("latency_cycles")
        if isinstance(lc, list):
            lat = lc[0] if len(lc) > 0 else None
        else:
            lat = entry.get("latency_reg_cycles")
            if lat is None:
                lat = entry.get("latency_reg")
        th = entry.get("throughput")
        if isinstance(th, list):
            tp = th[0] if len(th) > 0 else None
        else:
            tp = entry.get("throughput_reg")
    if lat is None and not mem and not isinstance(entry.get("latency_cycles"), list):
        lat = entry.get("latency")
    if tp is None and not mem and not isinstance(entry.get("throughput"), list):
        tp = entry.get("throughput")
    uops = entry.get("uops")
    if isinstance(uops, list):
        uops = uops[1] if (mem and len(uops) > 1) else (uops[0] if uops else None)
    ports = entry.get("ports")
    if isinstance(ports, list) and ports and isinstance(ports[0], list):
        ports = ports[1] if (mem and len(ports) > 1) else ports[0]
    if lat is None and tp is None and uops is None:
        return None
    return [
        _float(lat) if lat is not None else float("nan"),
        _float(tp) if tp is not None else float("nan"),
        _float(uops) if uops is not None else float("nan"),
        _ports(ports),
    ]


def _float(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _lookup(model, insn):
    actual = _operands(insn)
    best = None
    for name in _candidates(insn):
        for pattern, cost, penalty in model.get(name.lower(), ()):
            score = _score(pattern, actual)
            if score is None:
                continue
            score += penalty
            if best is None or score < best[0]:
                best = (score, cost)
    if best is None:
        return None
    return tuple(
        float("nan") if value is None and index < 3 else value
        for index, value in enumerate(best[1])
    )


def _operands(insn):
    out = []
    for operand in getattr(insn, "operands", None) or ():
        kind = operand.type
        if kind == capstone.x86.X86_OP_REG:
            try:
                name = insn.reg_name(operand.reg)
            except Exception:  # pragma: no cover - defensive
                name = ""
            out.append(("reg", int(operand.size or 0) * 8, _reg_class(name)))
        elif kind == capstone.x86.X86_OP_MEM:
            out.append(("mem", int(operand.size or 0) * 8, False))
        elif kind == capstone.x86.X86_OP_IMM:
            out.append(("imm", int(operand.size or 0) * 8, False))
    return tuple(out)


def _candidates(insn):
    words = str(getattr(insn, "mnemonic", "") or "").strip().lower().split()
    prefixes = []
    while words and words[0] in _PREFIXES:
        prefixes.append(words.pop(0))
    if not words:
        return ()
    base = _canonical(" ".join(words))
    names = []
    if prefixes:
        names.append(f"{_PREFIX_NAMES.get(prefixes[0], prefixes[0].upper())} {base}")
    names.append(base)
    if base == "RETFQ":
        names.extend(("RETFD", "RETFW", "RET"))
    return tuple(dict.fromkeys(names))


def _canonical(mnemonic):
    word = str(mnemonic or "").strip().lower()
    if " " not in word:
        suffix = word[1:] if word.startswith("j") else word
        if suffix in _COND:
            return f"J{_COND[suffix]}"
        if word.startswith("cmov") and word[4:] in _COND:
            return f"CMOV{_COND[word[4:]]}"
        if word.startswith("set") and word[3:] in _COND:
            return f"SET{_COND[word[3:]]}"
        if word in _ALIASES:
            return _ALIASES[word]
    return word.upper()


def _score(pattern, actual):
    if pattern == ["__mem__"]:
        return 0 if any(k == "mem" for k, _, _ in actual) else None
    if not pattern:
        has_mem = any(k == "mem" for k, _, _ in actual)
        return 10 if has_mem else 0
    if len(pattern) != len(actual):
        return None
    total = 0
    for (kind, width, register), (real, real_width, real_register) in zip(
        pattern, actual
    ):
        if kind != real:
            return None
        if kind == "reg":
            if register and real_register and register != real_register:
                return None
            is_gpr = register == "gpr" or (not register and real_register == "gpr")
            if is_gpr and width and real_width and width != real_width:
                return None
        elif kind == "mem" and width and real_width:
            total += abs(width - real_width)
    return total


@functools.cache
def assemble(asm, addr=0):
    encoding, _ = assembler().asm(asm, addr)
    return bytes(encoding)


def imm(v):
    try:
        value = int(v)
    except (TypeError, ValueError):
        return str(v)
    return _imm(value)


@functools.cache
def canonical_data_reg(name):
    n = str(name).strip().lower()
    if n.startswith("arg"):
        try:
            idx = int(n[3:], 0)
        except ValueError:
            idx = None
        if idx is not None and 0 <= idx < len(_ARG_REGS):
            return _ARG_REGS[idx]
    return n


def arg_alias(reg):
    try:
        canon = canonical_data_reg(reg)
    except Exception:
        return None
    try:
        idx = _ARG_REGS.index(canon)
    except ValueError:
        return None
    return f"arg{idx}"


def data_reg_keys(reg):
    try:
        canon = canonical_data_reg(reg)
    except Exception:
        canon = str(reg).strip().lower()
    keys = {str(reg), canon}
    try:
        alias = arg_alias(canon)
    except Exception:
        alias = None
    if alias:
        keys.add(alias)
        keys.add(alias.lower())

    out = set()
    for k in keys:
        if k is None:
            continue
        s = str(k).strip()
        if s:
            out.add(s)
            out.add(s.lower())
    return out


@functools.cache
def normalize_asm(code):
    if not code:
        return code

    def _repl(m):
        prefix, num, suffix = m.group(1), m.group(2), m.group(3)
        try:
            v = int(num, 10)
        except ValueError:
            return m.group(0)
        return f"{prefix}0x{v & 0xFFFFFFFFFFFFFFFF:x}{suffix}"

    return re.sub(r"(,\s*)(-?\d+)[ \t]*(;|$|\n)", _repl, code)


def tsc_reader_bytes():
    return assemble(_TSC_READER_ASM)


@functools.cache
def cpuid_tsc_hz():
    try:
        page = mmap.mmap(
            -1,
            len(_CPUID_TSC_CODE),
            prot=mmap.PROT_READ | mmap.PROT_WRITE | mmap.PROT_EXEC,
            flags=mmap.MAP_PRIVATE | mmap.MAP_ANONYMOUS,
        )
    except Exception:
        return None
    try:
        page.write(_CPUID_TSC_CODE)
        fn = ctypes.CFUNCTYPE(None, ctypes.c_uint32, ctypes.POINTER(ctypes.c_uint32))(
            ctypes.addressof(ctypes.c_char.from_buffer(page))
        )
        out = (ctypes.c_uint32 * 4)()
        fn(0x15, out)
        denominator, numerator, crystal = int(out[0]), int(out[1]), int(out[2])
        if denominator and numerator and crystal:
            hz = crystal * numerator // denominator
            return hz if hz > 0 else None
    except Exception:
        return None
    finally:
        try:
            page.close()
        except Exception:
            pass
    return None


def data_reload_asm(data):
    if not data or not data.get("reg"):
        return ""
    return "\n".join(
        f"mov {canonical_data_reg(reg)}, {imm(_first_val(val))}"
        for reg, val in data.get("reg", {}).items()
    )


def data_setup_asm(data):
    if not data:
        return ""
    asm = []
    for addr_str, val in data.get("mem", {}).items():
        s = str(addr_str).strip()
        is_range = s.endswith(":")
        base_str = s[:-1].strip() if is_range else s
        try:
            base = int(base_str, 0)
        except (TypeError, ValueError):
            continue
        if is_range:
            if isinstance(val, (bytes, bytearray)):
                vals = list(bytes(val))
            elif isinstance(val, str):
                vals = list(val.encode())
            elif isinstance(val, (list, tuple)):
                vals = list(val)
            else:
                vals = [val]
            for i, v in enumerate(vals):
                try:
                    iv = int(v, 0) if isinstance(v, str) else int(v)
                except (TypeError, ValueError) as exc:
                    raise ValueError(
                        f"byte range value {v!r} at 0x{base + i:x} must be 0..255"
                    ) from exc
                if not 0 <= iv <= 0xFF:
                    raise ValueError(
                        f"byte range value {v!r} at 0x{base + i:x} "
                        "must be 0..255; use a single address for "
                        "wider stores"
                    )
                asm.append(f"mov r12, {imm(base + i)}")
                asm.append(f"mov byte ptr [r12], {imm(iv)}")
        else:
            asm.extend(_store_asm(base, _first_val(val)))
    if data.get("reg"):
        asm.extend(data_reload_asm(data).splitlines())
    return "\n".join(asm)


def call_asm(target):
    return f"mov rax, {imm(target)}\ncall rax\n"


def argv_regs(argc, argv, envp):
    return {"rdi": int(argc), "rsi": int(argv), "rdx": int(envp)}


def argv_asm(frame):
    if not frame:
        return "", "", ""
    save = int(frame["save"])
    sp = int(frame["sp"]) - 8
    enter = "\n".join(
        [
            f"mov {_ARGV_SCRATCH}, {save:#x}",
            f"mov [{_ARGV_SCRATCH}], rsp",
            f"mov {_ARGV_SCRATCH}, {sp:#x}",
            f"mov rsp, {_ARGV_SCRATCH}",
        ]
    )
    leave = "\n".join(
        [f"mov {_ARGV_SCRATCH}, {save:#x}", f"mov rsp, [{_ARGV_SCRATCH}]"]
    )
    load = "\n".join(
        f"mov {reg}, {int(frame[key]):#x}"
        for reg, key in zip(_ARGV_REGS, ("argc", "argv", "envp"))
        if key in frame
    )
    return enter, leave, load


def stack_refresh_asm(
    base, size, src=None, iterations=0, zero=False, rows=None, restores=None
):
    try:
        base = int(base)
        size = int(size) & ~7
        iterations = int(iterations)
        rows = iterations if rows is None else int(rows)
    except (TypeError, ValueError):
        return ""
    if size <= 0:
        return ""

    def _wrapped(body, preserve_rax=False):
        saved = [
            "mov rbx, rdi",
            "mov rbp, rsi",
            "mov r11, rcx",
            "mov r12, r14",
            "mov r13, r15",
        ]
        restored = [
            "mov rdi, rbx",
            "mov rsi, rbp",
            "mov rcx, r11",
            "mov r14, r12",
            "mov r15, r13",
        ]
        if preserve_rax:
            saved.append("mov r14, rax")
            restored.insert(0, "mov rax, r14")
        return "\n".join([*saved, *body, *restored])

    if zero:
        return _wrapped(
            [
                f"mov rdi, {base:#x}",
                "xor eax, eax",
                f"mov rcx, {size // 8:#x}",
                "rep stosq",
            ],
            preserve_rax=True,
        )
    if src is None or iterations <= 0:
        return ""
    if rows <= 0 or rows > iterations:
        rows = iterations
    elif rows < iterations and rows & (rows - 1):
        rows = 1 << (rows.bit_length() - 1)
    wrap = 0 < rows < iterations
    lines = [
        f"mov r14, {iterations:#x}",
        "sub r14, r8",
    ]
    if wrap:
        lines.append(f"and r14, {rows - 1:#x}")
    lines.extend(
        [
            f"imul r14, r14, {size:#x}",
            f"mov r15, {int(src):#x}",
            "add r14, r15",
            f"mov rdi, {base:#x}",
            "mov rsi, r14",
            f"mov rcx, {size // 8:#x}",
            "rep movsq",
        ]
    )
    for item in restores or ():
        try:
            addr, values = item
            addr = int(addr)
            values = int(values)
        except (TypeError, ValueError):
            continue
        lines.extend(
            (
                f"movabs r14, {imm(values)}",
                "mov r15, [r14 + r8*8]",
                f"movabs rdi, {imm(addr)}",
                "mov [rdi], r15",
            )
        )
    return _wrapped(lines)


_CALL_SEQ_ORDER = (
    "rax",
    "rcx",
    "rdx",
    "rsi",
    "rdi",
    "rbx",
    "rbp",
    "r8",
    "r9",
    "r10",
    "r11",
)
_REPEAT_SAFE_GPRS = frozenset(
    {
        "rax",
        "rcx",
        "rdx",
        "rsi",
        "rdi",
        "r8",
        "r9",
        "r10",
        "r11",
    }
)


def _call_wrapper(regs):
    regs = list(regs)
    pre = [f"push {reg}" for reg in regs]
    post = [f"pop {reg}" for reg in reversed(regs)]
    if len(regs) % 2:
        pre.append("sub rsp, 8")
        post.insert(0, "add rsp, 8")
    return "\n".join(pre), "\n".join(post)


def call_seq_asm(
    target=None,
    fence=False,
    serialize=False,
    preserve=(),
    target_reg=None,
):
    if target is None and not target_reg:
        raise ValueError("call_seq_asm needs a target address or target_reg")
    wanted = []
    for reg in preserve or ():
        try:
            canon = _canonical_reg(reg)
        except Exception as ex:
            raise ValueError(f"cannot preserve register {reg!r}") from ex
        if canon not in _CALL_SEQ_ORDER:
            raise ValueError(f"cannot preserve register {reg!r}")
        if canon not in wanted:
            wanted.append(canon)
    if target_reg is not None:
        try:
            canon_target = _canonical_reg(target_reg)
        except Exception as ex:
            raise ValueError(f"invalid target register {target_reg!r}") from ex
        if canon_target not in _CALL_SEQ_ORDER:
            raise ValueError(f"invalid target register {target_reg!r}")
        call_source = canon_target
    else:
        call_source = imm(target)
    if serialize:
        regs = [reg for reg in _CALL_SEQ_ORDER if reg in wanted]
        pre, post = _call_wrapper(regs)
        body = f"{pre}\n" if pre else ""
        tail = f"\n{post}" if post else ""
        return f"{body}mov rax, {call_source}\ncall rax\nxor eax, eax\ncpuid{tail}"
    regs = ["r8", "r9", "r10", "r11"] + [
        reg for reg in wanted if reg not in ("r8", "r9", "r10", "r11")
    ]
    pre, post = _call_wrapper(regs)
    body = "call rax\nlfence\n" if fence else "call rax\n"
    return f"{pre}\nmov rax, {call_source}\n{body}{post}"


def call_chain_asm(
    target,
    stub,
    count=1,
    fence=True,
    preserve=(),
    selector_reg="r8",
):
    try:
        count = max(1, int(count))
    except (TypeError, ValueError):
        count = 1
    selector = _canonical_reg(selector_reg)
    raw_selector = str(selector_reg).strip().lower()
    selector_byte = (
        raw_selector
        if raw_selector in ("ah", "bh", "ch", "dh")
        else _BYTE_REGS.get(selector)
    )
    if selector_byte is None:
        raise ValueError(
            f"call_chain_asm selector {selector_reg!r} is not a "
            "general-purpose register"
        )
    reserved = {_canonical_reg(reg) for reg in (preserve or ())}
    free = [reg for reg in ("rbp", "rbx") if reg != selector and reg not in reserved]
    if len(free) < 2:
        raise ValueError(
            f"call_chain_asm needs two scratch registers disjoint from "
            f"{selector!r} and {sorted(reserved)}"
        )
    holder, scratch = free
    call_seq = call_seq_asm(
        None,
        fence=fence,
        serialize=True,
        preserve=[*(preserve or ()), holder],
        target_reg=holder,
    )
    body = "\n".join([call_seq] * count)
    return (
        f"mov {holder}, {imm(target)}\n"
        f"mov {scratch}, {imm(stub)}\n"
        f"test {selector_byte}, 1\n"
        f"cmovnz {holder}, {scratch}\n"
        f"{body}"
    )


def call_seq_nop_asm(fence=False):
    body = "mov rax, 0\nlfence\n" if fence else "mov rax, 0\n"
    return (
        f"push r8\npush r9\npush r10\npush r11\n{body}pop r11\npop r10\npop r9\npop r8"
    )


def return_stub_bytes():
    return assemble("ret")


def ret_byte():
    return _RET_OP[0]


def repeat_safe_info_blob(blob, base=0):
    out = {"safe": False, "inputs": []}
    try:
        raw = bytes(blob or b"")
        base = int(base)
    except Exception:
        return out
    if not raw:
        return out
    md = detailed_disassembler()
    try:
        insns = list(md.disasm(raw, base))
    except Exception:
        return out
    if not insns:
        return out
    if sum(int(getattr(insn, "size", 0) or 0) for insn in insns) != len(raw):
        return out
    end = base + len(raw)
    has_ret = False
    entries = []
    for insn in insns:
        try:
            mnemonic = str(insn.mnemonic or "").lower()
        except Exception:
            return out
        if not mnemonic or mnemonic.startswith("rep"):
            return out
        try:
            if any(int(value) for value in (getattr(insn, "prefix", ()) or ())):
                return out
        except Exception:
            return out
        try:
            groups = set(insn.groups or ())
        except Exception:
            return out
        for group_name in ("X86_GRP_CALL", "X86_GRP_INT", "X86_GRP_PRIVILEGE"):
            group = getattr(capstone.x86, group_name, None)
            if group is not None and group in groups:
                return out
        is_ret = mnemonic in ("ret", "retq", "retn")
        if is_ret:
            has_ret = True
        elif mnemonic in _STATEFUL_MNEMONICS or mnemonic in _FAULT_MNEMONICS:
            return out
        jump_target = None
        group_jump = getattr(capstone.x86, "X86_GRP_JUMP", None)
        if group_jump is not None and group_jump in groups:
            jump_target = immediate_target(insn)
            if jump_target is None or not base <= int(jump_target) < end:
                return out
        try:
            operands = list(insn.operands or ())
        except Exception:
            return out
        for op in operands:
            try:
                otype = op.type
            except Exception:
                return out
            if otype == capstone.x86.X86_OP_MEM:
                if mnemonic not in ("lea", "leaq"):
                    return out
                for reg, allow_rip in (
                    (op.mem.base, True),
                    (op.mem.index, False),
                ):
                    if not reg:
                        continue
                    name = md.reg_name(reg)
                    canon = _canonical_reg(name)
                    if canon == "rip" and allow_rip:
                        continue
                    if canon not in _REPEAT_SAFE_GPRS:
                        return out
                seg = getattr(op.mem, "segment", 0)
                if seg:
                    seg_name = md.reg_name(seg)
                    if seg_name not in ("ds", "ss", "cs", "es"):
                        return out
                continue
            if otype != capstone.x86.X86_OP_REG:
                continue
            name = md.reg_name(op.reg)
            canon = _canonical_reg(name)
            if canon not in _REPEAT_SAFE_GPRS:
                return out
        reads, writes = set(), set()
        try:
            raw_reads, raw_writes = insn.regs_access()
        except Exception:
            raw_reads, raw_writes = (), ()
        for raw_reg in raw_reads:
            name = str(md.reg_name(raw_reg) or "").lower()
            canon = _canonical_reg(name)
            if canon in ("rsp", "rip"):
                continue
            if canon in ("eflags", "rflags", "flags"):
                reads.add("_flags")
                continue
            if canon in _REPEAT_SAFE_GPRS:
                reads.add(canon)
            elif name:
                return out
        for raw_reg in raw_writes:
            name = str(md.reg_name(raw_reg) or "").lower()
            canon = _canonical_reg(name)
            if canon in ("rsp", "rip"):
                continue
            if canon in ("eflags", "rflags", "flags"):
                writes.add("_flags")
                continue
            if canon in _REPEAT_SAFE_GPRS:
                writes.add(canon)
            elif name:
                return out
        try:
            address = int(insn.address)
            size = int(insn.size)
        except Exception:
            return out
        entries.append(
            {
                "address": address,
                "size": size,
                "mnemonic": mnemonic,
                "is_ret": is_ret,
                "jump": jump_target,
                "reads": reads,
                "writes": writes,
            }
        )
    if not has_ret:
        return out
    index_by_addr = {entry["address"]: i for i, entry in enumerate(entries)}
    successors = []
    for i, entry in enumerate(entries):
        succ = []
        next_i = i + 1
        if entry["is_ret"]:
            pass
        elif entry["jump"] is not None:
            target = index_by_addr.get(int(entry["jump"]))
            if target is None:
                return out
            succ.append(target)
            if not is_unconditional_jump(entry["mnemonic"]):
                if next_i >= len(entries):
                    return out
                succ.append(next_i)
        else:
            if next_i < len(entries):
                succ.append(next_i)
        successors.append(succ)
    live_in = [set() for _ in entries]
    changed = True
    while changed:
        changed = False
        for i in range(len(entries) - 1, -1, -1):
            live_out = set()
            for succ in successors[i]:
                live_out |= live_in[succ]
            new_live = entries[i]["reads"] | (live_out - entries[i]["writes"])
            if new_live != live_in[i]:
                live_in[i] = new_live
                changed = True
    inputs = live_in[0]
    if "_flags" in inputs:
        return out
    if any(reg not in _REPEAT_SAFE_GPRS for reg in inputs):
        return out
    out["safe"] = True
    out["inputs"] = sorted(inputs)
    return out


def repeat_safe_blob(blob, base=0):
    return bool(repeat_safe_info_blob(blob, base).get("safe"))


def differential_safe(asm_text, addr=0):
    text = str(asm_text or "")
    if not text.strip():
        return True
    if "lock " in text.lower():
        return False
    try:
        encoding = assemble(text, addr)
    except Exception:
        return False
    if not encoding:
        return False
    md = disassembler()
    try:
        md.detail = True
    except Exception:
        pass
    try:
        insns = md.disasm(bytes(encoding), addr)
    except Exception:
        return False
    for insn in insns:
        try:
            mnemonic = str(insn.mnemonic).lower()
        except Exception:
            return False
        if mnemonic.startswith("rep") or mnemonic in _STATEFUL_MNEMONICS:
            return False
        try:
            if any(op.type == capstone.x86.X86_OP_MEM for op in insn.operands):
                return False
        except Exception:
            return False
        for group in (
            capstone.x86.X86_GRP_JUMP,
            capstone.x86.X86_GRP_CALL,
            capstone.x86.X86_GRP_RET,
            capstone.x86.X86_GRP_INT,
        ):
            try:
                if insn.group(group):
                    return False
            except Exception:
                continue
    return True


def _latency_sink_insn(reg):
    try:
        canon = _canonical_reg(reg)
    except Exception:
        canon = str(reg or "").strip().lower()
    else:
        canon = str(canon or "").strip().lower()
    if canon in _SINK_GPRS:
        return f"test {canon}, {canon}"
    if canon.startswith("xmm"):
        return f"por {canon}, {canon}"
    if canon.startswith("ymm"):
        return f"vorps {canon}, {canon}, {canon}"
    if canon.startswith("zmm"):
        return f"vpord {canon}, {canon}, {canon}"
    return None


def latency_sink_asm(asm_text, addr=0):
    text = str(asm_text or "")
    if not text.strip():
        return ""
    try:
        encoding = assemble(text, addr)
    except Exception:
        return ""
    if not encoding:
        return ""
    md = disassembler()
    try:
        md.detail = True
    except Exception:
        pass
    try:
        insns = list(md.disasm(bytes(encoding), addr))
    except Exception:
        return ""
    if not insns:
        return ""
    reads_mem = False
    sinks = []
    seen = set()
    for insn in insns:
        try:
            mnemonic = str(insn.mnemonic).lower()
        except Exception:
            return ""
        if mnemonic.startswith("rep") or mnemonic in _STATEFUL_MNEMONICS:
            return ""
        for group in (
            capstone.x86.X86_GRP_JUMP,
            capstone.x86.X86_GRP_CALL,
            capstone.x86.X86_GRP_RET,
            capstone.x86.X86_GRP_INT,
        ):
            try:
                if insn.group(group):
                    return ""
            except Exception:
                continue
        try:
            operands = insn.operands
        except Exception:
            continue
        for op in operands:
            try:
                otype = op.type
                access = op.access
            except Exception:
                continue
            if otype == capstone.x86.X86_OP_MEM:
                if access & capstone.CS_AC_WRITE:
                    return ""
                if mnemonic not in ("lea", "leaq") and access & capstone.CS_AC_READ:
                    reads_mem = True
                continue
            if otype != capstone.x86.X86_OP_REG:
                continue
            if not access & capstone.CS_AC_WRITE:
                continue
            try:
                name = md.reg_name(op.reg)
            except Exception:
                continue
            sink = _latency_sink_insn(_canonical_reg(name))
            if sink is None or sink in seen:
                continue
            seen.add(sink)
            sinks.append(sink)
    if not reads_mem or not sinks:
        return ""
    return "\n".join(sinks)


def stack_pointer(state):
    return state.regs.rsp


def set_stack_pointer(state, value):
    state.regs.rsp = value


def preserve_steer_asm(code):
    return wrap_preserve_asm(code, _STEER_PRESERVE_REGS)


def asm_syntax(syntax="intel"):
    if str(syntax or "intel").strip().lower() == "att":
        return ".att_syntax"
    return ".intel_syntax"


def is_asm_source(path):
    return str(path).lower().endswith(_ASM_SOURCE_SUFFIXES)


def asm_name_regex():
    return _ASM_NAME_PATTERN


def asm_label_def_regex():
    return _ASM_LABEL_DEF


def asm_labels(text):
    text = str(text or "")
    found = [
        (m.group(1), m.start(), m.end()) for m in _ASM_LABEL_PATTERN.finditer(text)
    ]
    out = []
    for index, (name, _start, position) in enumerate(found):
        stop = found[index + 1][1] if index + 1 < len(found) else len(text)
        out.append((name, position, stop - position))
    return out


def uses_rdpmc(code):
    return "rdpmc" in str(code or "").lower()


def nop_asm():
    return "nop;"


def _mnemonic(mnemonic):
    return str(mnemonic or "").strip().lower()


def _mnemonic_in(mnemonic, names):
    return _mnemonic(mnemonic) in names


def is_unconditional_jump(mnemonic):
    return _mnemonic_in(mnemonic, ("jmp", "jmpq", "ljmp"))


def contains_call(code):
    for line in str(code or "").splitlines():
        line = _ASM_COMMENT.sub(" ", line)
        if line.lstrip().startswith(";"):
            continue
        line = re.split(r"\s+;", line, maxsplit=1)[0]
        if any(_ASM_CALL.search(part) for part in line.split(";")):
            return True
    return False


def loop_asm(code):
    out = [s.strip() for s in _ASM_SEMI_NL.split(str(code or "")) if s.strip()]
    while len(out) > 1 and out[-1].strip().lower() in ("ret", "retq", "retn"):
        out.pop()
    return "; ".join(out) + ";" if out else ""


def native_align(kind):
    key = str(kind).strip().lower()
    try:
        return _NATIVE_ALIGN[key]
    except KeyError as ex:
        raise ValueError(
            f"architecture x86_64 has no native {key or kind!r} alignment; "
            f"supported: {', '.join(sorted(_NATIVE_ALIGN))}"
        ) from ex


def align_directive(align):
    try:
        align = int(align)
    except (TypeError, ValueError):
        return ""
    if align <= 1:
        return ""
    return f".align {align}"


def wrap_preserve_asm(code, regs):
    regs = [str(reg).strip() for reg in (regs or ()) if str(reg).strip()]
    if not regs:
        return str(code or "")
    parts = [*(f"push {reg}" for reg in regs), str(code or "")]
    parts.extend(f"pop {reg}" for reg in reversed(regs))
    return "\n".join(part for part in parts if str(part).strip())


@functools.cache
def mov_assembles(line):
    try:
        assemble(line)
    except Exception:
        return False
    return True


def model_reg_asm(regs):
    lines = []
    for name, value in sorted((regs or {}).items()):
        try:
            value = int(value) & 0xFFFFFFFFFFFFFFFF
        except (TypeError, ValueError):
            continue
        line = f"mov {name}, 0x{value:x}"
        if mov_assembles(line):
            lines.append(line)
    return lines


def model_probe_asm(regs, body):
    text = normalize_asm(
        "\n".join(
            [
                "sub rsp, 0x8",
                *model_reg_asm(regs),
                str(body or ""),
                "add rsp, 0x8",
                "ret",
            ]
        )
    )
    try:
        return bytes(assemble(text))
    except Exception:
        return None


def asm_error_hint(code, message):
    if "Invalid operand" in message or "KS_ERR_ASM_INVALIDOPERAND" in message:
        return (
            f"invalid assembly for {code!r}: {message}. "
            "Note `idiv`/`div` take a single r/m operand (e.g. `idiv ecx` "
            "with `--data.eax=.. --data.edx=.. "
            "`--data.ecx=..` and "
            "`--backend loop`), and `imul` needs 2-3 operands "
            "(e.g. `imul eax, eax, 42`)."
        )
    if "KS_ERR_ASM_MNEMONICFAIL" in message or "Invalid mnemonic" in message:
        return (
            f"invalid assembly for {code!r}: {message}. A snippet is Intel-syntax "
            "instructions (`mov eax, 42`, `imul eax, eax, 42`); a `FILE:SYMBOL` "
            "is measured with `perf benchmark FILE --list` to list its symbols."
        )
    return None


def jump_asm(target):
    return f"jmp {imm(target)}"


def setup_jump_asm(setup_asm, target):
    return f"{setup_asm.rstrip(chr(10))}\n" + jump_asm(target)


def map_stack(state, size=None, align=16, mode="random", seed=None, init_zero=True):
    try:
        size = (
            int(size, 0)
            if isinstance(size, str)
            else int(size)
            if size is not None
            else _STACK_SIZE
        )
    except (TypeError, ValueError):
        size = _STACK_SIZE
    if size <= 0:
        size = _STACK_SIZE
    try:
        align = (
            int(align, 0)
            if isinstance(align, str)
            else int(align)
            if align is not None
            else 16
        )
    except (TypeError, ValueError):
        align = 16
    if align < 1 or (align & (align - 1)):
        raise ValueError(f"stack align must be a power of two >= 1, got {align!r}")
    if align > size // 2:
        raise ValueError(
            f"stack align {align} must not exceed half the stack size {size}"
        )
    mode = str(mode).strip().lower() if isinstance(mode, str) else None
    if mode not in ("random", "zero", "fixed"):
        raise ValueError(
            f"stack mode must be 'random', 'zero' or 'fixed', got {mode!r}"
        )
    state.memory.map_region(_STACK_ADDR, size, 7, init_zero=bool(init_zero))
    rsp = _STACK_ADDR + size // 2
    rsp &= ~(align - 1)
    rsp = max(rsp, _STACK_ADDR)
    state.regs.rsp = rsp
    if mode in ("random", "fixed"):
        span = min(size, _STACK_INIT_WINDOW)
        start = max(_STACK_ADDR, min(rsp - span // 2, _STACK_ADDR + size - span))
        if seed is None:
            payload = os.urandom(span)
        else:
            payload = random.Random(int(seed)).randbytes(span)
        state.memory.store(start, payload)


def uses_stack(code, addr=0):
    raw = bytes(code or b"")
    if not raw:
        return False
    md = disassembler()
    try:
        md.detail = True
    except Exception:  # pragma: no cover
        pass
    try:
        insns = md.disasm(raw, int(addr))
    except Exception:  # pragma: no cover
        return True
    sp = capstone.x86.X86_REG_RSP
    fp = capstone.x86.X86_REG_RBP
    seen = 0
    for insn in insns:
        seen += int(insn.size)
        try:
            mnemonic = str(insn.mnemonic).lower()
        except Exception:  # pragma: no cover
            mnemonic = ""
        if mnemonic in ("enter", "iret", "iretd", "iretq"):
            return True
        try:
            reads, writes = insn.regs_access()
        except Exception:  # pragma: no cover
            continue
        if sp in reads or sp in writes or fp in reads or fp in writes:
            return True
    return seen < len(raw)


def read_ip(regs):
    return getattr(regs, _IP_REGISTER)


def write_ip(regs, addr):
    setattr(regs, _IP_REGISTER, addr)


def get_ip(state):
    return read_ip(state.regs)


def set_ip(state, addr):
    write_ip(state.regs, addr)


def read_thread_pointer(regs):
    return getattr(regs, _THREAD_POINTER_REGISTER)


def get_return(state):
    return getattr(state.regs, _RETURN_REGISTER)


def argument_register(index):
    return _ARG_REGS[int(index)]


def flag_register():
    return _FLAGS_REGISTER


def flag_part_registers():
    return _FLAG_PART_REGISTERS


def is_vector_register(name):
    return _reg_class(str(name or "")) in ("xmm", "ymm", "zmm")


def is_stopping_mnemonic(mnemonic):
    return is_return_mnemonic(mnemonic) or _mnemonic(mnemonic) in (
        "hlt",
        "ud2",
        "int3",
    )


def validate_cache_key(key, value):
    tiers = _CACHE_TIERS_BY_KEY.get(key)
    if not tiers or not isinstance(value, dict):
        return
    for name in value:
        error = _tier_key_error(key, name, tiers)
        if error is not None:
            raise error


def data_cache_levels(config):
    return _tier_levels(config, "dcache", _DATA_TIERS)


def instruction_cache_levels(config):
    return _tier_levels(config, "icache", _CACHE_TIERS_BY_KEY["icache"])


def data_tlb_levels(config):
    return _tier_levels(config, "dtlb", _CACHE_TIERS_BY_KEY["dtlb"])


def instruction_tlb_levels(config):
    return _tier_levels(config, "itlb", _CACHE_TIERS_BY_KEY["itlb"])


def cache_levels(config, kind):
    tiers = _CACHE_TIERS_BY_KEY.get(kind)
    if tiers is None:
        raise ValueError(f"unknown cache kind {kind!r}")
    return _tier_levels(config, kind, tiers)


def normalize_cache_spec(value, tiers=_DATA_TIERS):
    tiers = tuple(tiers) or _DATA_TIERS
    primary = tiers[0]
    if value is None:
        return None
    if isinstance(value, str):
        shortcut = _shortcut_levels(tiers, value)
        if shortcut:
            return shortcut
        rate = _rate(value)
        return _plain_rate(primary, tiers, rate) if rate is not None else None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            rate = max(0, min(100, int(value)))
        except (TypeError, ValueError):
            return None
        return _plain_rate(primary, tiers, rate)
    if not isinstance(value, dict):
        return None
    src = value.get("hit_rate", None)
    if src is None:
        src = {k: v for k, v in value.items() if k != "hit_rate"}
    if isinstance(src, (int, float)) and not isinstance(src, bool):
        try:
            rate = max(0, min(100, int(src)))
        except (TypeError, ValueError):
            return None
        return {primary: rate}
    if not isinstance(src, dict):
        return None
    cache_key = _cache_key_for_tiers(tiers)
    out = {}
    for name, raw in src.items():
        error = _tier_key_error(cache_key, name, tiers) if cache_key else None
        if error is not None:
            raise error
        tier = (
            _config_tier(cache_key, name)
            if cache_key
            else _config_tier_name(name, tiers)
        )
        if tier is None:
            continue
        rate = _rate(raw)
        if rate is not None:
            out[tier] = rate
    return out or None


def resolve_mem_cache(config):
    out = {}
    if not isinstance(config, dict):
        return out
    for key, tiers in _CACHE_TIERS_BY_KEY.items():
        for cache in _collect_cache_dicts(config, keys=(key,)):
            for name, entry in cache.items():
                if name == "mem":
                    raise ValueError(
                        f"unknown cache key 'mem'; use {key!r} directly "
                        f"(e.g. {{{key!r}: {{'0x1000': 'hot'}}}})"
                    )
                error = _tier_key_error(key, name, tiers)
                if error is not None:
                    raise error
                tag = _config_tier(key, name)
                if tag is not None:
                    _, addrs = _split_default_addrs(entry)
                    for addr, level_spec in addrs.items():
                        rate = _entry_rate(tag, level_spec)
                        if rate is not None:
                            _merge_mem_cache(out, addr, {tag: rate})
                    for reg, level_spec in _split_default_regs(entry).items():
                        rate = _entry_rate(tag, level_spec)
                        if rate is not None:
                            _merge_mem_cache(out, reg, {tag: rate})
                    continue
                if str(name) == "hit_rate":
                    continue
                s = str(name).strip()
                if _is_addr_key(s):
                    try:
                        _merge_mem_cache(
                            out, int(s, 0), normalize_cache_spec(entry, tiers)
                        )
                    except (TypeError, ValueError):
                        continue
                elif _is_reg_key(s):
                    try:
                        canon = canonical_data_reg(s)
                    except Exception:
                        canon = s.lower()
                    _merge_mem_cache(out, canon, normalize_cache_spec(entry, tiers))
    return out


@functools.cache
def has_cldemote():
    try:
        with open("/proc/cpuinfo", encoding="utf-8") as fh:
            for line in fh:
                if line.startswith("flags"):
                    _, _, flags = line.partition(":")
                    if "cldemote" in flags.split():
                        return True
    except OSError:
        pass
    return False


@functools.cache
def cldemote_asm(address_reg):
    n = str(address_reg).strip().lower()
    if n not in _REG_CODES:
        raise ValueError(f"unknown register {address_reg!r} for cldemote")
    code, ext = _REG_CODES[n]
    prefix = "0x41, " if ext else ""
    low = code & 0x7
    if low == 4:
        return f".byte {prefix}0x0F, 0x1C, 0x04, 0x24"
    if low == 5:
        return f".byte {prefix}0x0F, 0x1C, 0x45, 0x00"
    return f".byte {prefix}0x0F, 0x1C, 0x{low:02x}"


def settle_asm(n=_SETTLE_PAUSES):
    try:
        n = int(n)
    except (TypeError, ValueError):
        n = 0
    if n <= 0:
        return ""
    return "\n".join(["pause"] * n)


def page_runs(addresses, merge_gap=_TLB_MERGE_GAP, max_pages=_TLB_RUN_PAGES, avoid=()):
    pages = sorted({int(a) & ~(mmap.PAGESIZE - 1) for a in addresses or ()})
    runs = _merge_pages(pages, merge_gap, max_pages)
    if not avoid:
        return runs
    blocked = sorted({int(a) & ~(mmap.PAGESIZE - 1) for a in avoid})
    parts = []
    for run in runs:
        for part in _split_run(run, blocked):
            if not part:
                continue
            start, count = part
            stop = start + count * mmap.PAGESIZE
            index = bisect.bisect_left(pages, start)
            if index < len(pages) and pages[index] < stop:
                parts.append(part)
    return parts


def tlb_restore_asm(meta, tlb=None):
    if not meta or not (meta.get("mem_addrs") or meta.get("l1i_addrs")):
        return ""
    tlb = tlb if tlb is not None else (meta.get("tlb_levels") or {})
    l1i_set = set(meta.get("l1i_addrs") or [])
    data_addrs = [a for a in meta.get("mem_addrs") or [] if a not in l1i_set]
    l1i_levels = {}
    for a in l1i_set:
        level_spec = (meta.get("mem_levels") or {}).get(a)
        level_spec = (
            {k: v for k, v in level_spec.items() if k == "L1i" or k in _TLB_TIERS}
            if isinstance(level_spec, dict)
            else {}
        )
        l1i_levels[a] = {"L1i": 100, **level_spec}
    blocked = list(meta.get("tlb_avoid") or ())
    parts = []
    for addresses, levels, extra, avoid in (
        (data_addrs, meta.get("mem_levels"), {"TLBd": tlb.get("TLBd")}, l1i_set),
        (list(l1i_set), l1i_levels, {"TLBi": tlb.get("TLBi")}, data_addrs),
    ):
        groups = _evict_groups(addresses, lambda _tier: 100, levels, extra)
        for tier in _TLB_TIERS:
            block = _tlb_block(groups[tier], _PROT_RWX, False, (*avoid, *blocked))
            if block:
                parts.append(block)
    return "\n".join(parts)


def evict(
    addresses,
    levels=None,
    reg="r12",
    settle=_SETTLE_PAUSES,
    cldemote=None,
    mem_levels=None,
    tlb_levels=None,
    avoid=(),
    tlb_toggle=True,
):
    if not addresses:
        return ""
    levels = levels or {"L1d": 100, "L2": 100, "L3": 100}
    mem_levels = mem_levels or {}
    tlb_levels = tlb_levels or {}

    def _rate(tier):
        try:
            raw = int(_tier_rate(levels, tier) or 0)
        except (TypeError, ValueError):
            return 0
        return max(0, min(100, raw))

    groups = _evict_groups(addresses, _rate, mem_levels, tlb_levels)

    use_cldemote = bool(has_cldemote()) if cldemote is None else bool(cldemote)
    lines = []
    for a in groups["L1d"]:
        lines.append(f"mov rax, [{imm(a)}]")
        lines.append("mfence")
    for a in groups["L1i"]:
        lines.append(f"mov {reg}, {imm(a)}")
        lines.append(f"clflushopt [{reg}]")
        lines.append("mfence")
    for tier, prot in (("TLBi", _PROT_RX), ("TLBd", _PROT_RW)):
        block = _tlb_block(groups[tier], prot, True, avoid, tlb_toggle)
        if block:
            lines.append(block)
    for a in groups["L2"]:
        lines.append(f"mov {reg}, {imm(a)}")
        lines.append(f"clflushopt [{reg}]")
        lines.append("mfence")
        lines.append(f"prefetcht1 [{reg}]")
    for a in groups["L3"]:
        if use_cldemote:
            lines.append(f"mov rax, [{imm(a)}]")
            lines.append("mfence")
            lines.append(f"mov {reg}, {imm(a)}")
            lines.append(cldemote_asm(reg))
        else:
            lines.append(f"mov {reg}, {imm(a)}")
            lines.append(f"clflushopt [{reg}]")
            lines.append("mfence")
            lines.append(f"prefetcht2 [{reg}]")
    for a in groups["DRAM"]:
        lines.append(f"mov {reg}, {imm(a)}")
        lines.append(f"clflushopt [{reg}]")
        lines.append("mfence")

    lines.append(settle_asm(settle))
    return "\n".join(lines).rstrip()


def steer_asm(
    meta,
    data_ptr,
    settle=_SETTLE_PAUSES,
    mem_levels=None,
    write_values=True,
    tlb=None,
    tlb_toggle=True,
):
    if not meta or not (meta.get("mem_addrs") or meta.get("l1i_addrs")):
        return ""
    if mem_levels is None:
        mem_levels = meta.get("mem_levels")
    tlb = tlb if tlb is not None else (meta.get("tlb_levels") or {})
    l1i_addrs = meta.get("l1i_addrs") or []
    l1i_set = set(l1i_addrs)
    data_addrs = [a for a in meta.get("mem_addrs") or [] if a not in l1i_set]
    blocked = list(meta.get("tlb_avoid") or ())
    parts = []
    if meta.get("mem_addrs"):
        parts.extend(
            p
            for p in (
                _value_write_loop(meta, data_ptr) if write_values else None,
                evict(
                    data_addrs,
                    meta.get("levels"),
                    settle=settle,
                    mem_levels=mem_levels,
                    tlb_levels={"TLBd": (tlb or {}).get("TLBd")},
                    avoid=(*l1i_addrs, *blocked),
                    tlb_toggle=tlb_toggle,
                ),
            )
            if p
        )
    if l1i_addrs:
        l1i_levels = {}
        for a in l1i_addrs:
            level_spec = (mem_levels or {}).get(a)
            level_spec = (
                {k: v for k, v in level_spec.items() if k == "L1i" or k in _TLB_TIERS}
                if isinstance(level_spec, dict)
                else {}
            )
            l1i_levels[a] = {"L1i": 100, **level_spec}
        p = evict(
            l1i_addrs,
            None,
            settle=settle,
            mem_levels=l1i_levels,
            tlb_levels={"TLBi": (tlb or {}).get("TLBi")},
            avoid=(*data_addrs, *blocked),
            tlb_toggle=tlb_toggle,
        )
        if p:
            parts.append(p)
    return "\n".join(parts)


def prime_asm(meta, data_ptr):
    if not meta or not meta.get("reg_col"):
        return ""
    cols = meta["K"]
    base = data_ptr or 0
    lines = ["push r14"]
    for name, c in meta["reg_col"].items():
        col_base = base + c * cols * 8
        lines.append(f"movabs r14, {imm(col_base)}")
        lines.append(f"mov {name}, [r14 + r8*8]")
    lines.append("pop r14")
    return "\n".join(lines)


def per_iter_asm(meta, data_ptr):
    parts = []
    if meta and meta.get("mem_addrs"):
        parts.append(_value_write_loop(meta, data_ptr))
    prime = prime_asm(meta, data_ptr) if meta else ""
    if prime:
        parts.append(prime)
    return "\n".join(parts)


def mem_regs(asm_text, addr=0):
    if not asm_text or not str(asm_text).strip():
        return set()
    try:
        encoding, _ = assembler().asm(str(asm_text), addr)
    except Exception:
        return set()
    if not encoding:
        return set()
    md = disassembler()
    try:
        md.detail = True
    except Exception:
        pass
    regs = set()
    try:
        insns = md.disasm(bytes(encoding), addr)
    except Exception:
        return set()
    for insn in insns:
        try:
            operands = insn.operands
        except Exception:
            continue
        for op in operands:
            try:
                is_mem = op.type == capstone.x86.X86_OP_MEM
            except Exception:
                continue
            if not is_mem:
                continue
            for attr in ("base", "index"):
                try:
                    code = getattr(op.mem, attr)
                except Exception:
                    continue
                if code:
                    try:
                        regs.add(_canonical_reg(md.reg_name(code)))
                    except Exception:
                        pass
    return regs


def used_regs(asm_text):
    if not asm_text:
        return set()
    return {_canonical_reg(m.group(0)) for m in _REG_PATTERN.finditer(asm_text)}


def pick_baselines(n, avoid=(), callee_saved=False):
    avoid_full = {_canonical_reg(r) for r in (avoid or ())}
    pool = list(_CALLEE_SAVED_BASELINES) + ([] if callee_saved else ["r11"])
    free = [r for r in pool if r not in avoid_full]
    if len(free) < n:
        raise ValueError(
            f"cannot pick {n} baseline register(s) disjoint from "
            f"{sorted(avoid_full)}; free callee-saved: {free}"
        )
    return free[:n]


def timing_regs(events="duration_time", callee_saved=False, avoid=()):
    if isinstance(events, str):
        events = [events]
    regs = pick_baselines(len(events), avoid=avoid, callee_saved=callee_saved)
    if len(events) == 1 and not callee_saved:
        if _canonical_reg("r11") not in {_canonical_reg(r) for r in (avoid or ())}:
            regs = ["r11"]
    return list(regs)


def guard_asm(regs):
    regs = [str(r).strip().lower() for r in (regs or []) if str(r).strip()]
    seen, uniq = set(), []
    for r in regs:
        if r not in seen:
            seen.add(r)
            uniq.append(r)
    if not uniq:
        return "", ""
    pre = [f"push {r}" for r in uniq]
    if len(uniq) % 2:
        pre.append("lea rsp, [rsp-8]")
    pre.append(f"lea rsp, [rsp-{int(_RED_ZONE)}]")
    post = [f"lea rsp, [rsp+{int(_RED_ZONE)}]"]
    if len(uniq) % 2:
        post.append("lea rsp, [rsp+8]")
    post.extend(f"pop {r}" for r in reversed(uniq))
    return ("\n".join(pre), "\n".join(post))


def timed_guard(events="duration_time", callee_saved=False, avoid=()):
    regs = list(_HARNESS_LOOP_REGS)
    for reg in timing_regs(events, callee_saved=callee_saved, avoid=avoid):
        if reg not in regs:
            regs.append(reg)
    return guard_asm(regs)


def timing(events="duration_time", indices=None, callee_saved=False, avoid=()):
    if events is None:
        events = "duration_time"
    if isinstance(events, str):
        events = [events]
    else:
        events = list(events)

    if isinstance(indices, int) or indices is None:
        indices = [indices] * len(events)
    else:
        indices = list(indices)
    if len(indices) < len(events):
        raise ValueError(
            f"{len(events)} event(s) need {len(events)} counter index/indices; "
            f"got {len(indices)}"
        )

    def _read(i):
        if _is_duration_event(events[i]):
            return "lfence\nrdtsc\nshl rdx, 32\nor rax, rdx"
        idx = indices[i]
        if idx is None:
            raise ValueError(f"event {events[i]!r} requires an rdpmc counter index")
        return f"mov ecx, {imm(idx)}\nlfence\nrdpmc\nlfence\nshl rdx, 32\nor rax, rdx"

    if len(events) > len(_BASELINE_REGS):
        raise ValueError(
            f"too many simultaneous events ({len(events)}); "
            f"supported: {len(_BASELINE_REGS)}"
        )
    if callee_saved and len(events) > len(_BASELINE_REGS) - 1:
        raise ValueError(
            "too many simultaneous events for a throughput measurement; the "
            f"{len(events)}th event would need the volatile r11 baseline, "
            "which the timed loop body can clobber"
        )

    regs = timing_regs(events, callee_saved=callee_saved, avoid=avoid)

    _save = "push rcx\npushfq"
    _restore = "popfq\npop rcx"

    if len(events) == 1 and _is_duration_event(events[0]):
        base = regs[0]
        return (
            f"{_save}\nlfence\nrdtsc\nshl rdx, 32\nor rax, rdx\n"
            f"mov {base}, rax\nlfence\n{_restore}",
            f"{_save}\nrdtscp\nshl rdx, 32\nor rax, rdx\nlfence\n"
            f"sub rax, {base}\n"
            f"mov [r10], rax\nadd r10, {imm(8)}\nlfence\n{_restore}",
        )

    if len(events) == 1:
        base = regs[0]
        return (
            f"{_save}\n{_read(0)}\nmov {base}, rax\nlfence\n{_restore}",
            f"{_save}\n{_read(0)}\nsub rax, {base}\n"
            f"mov [r10], rax\nadd r10, {imm(8)}\nlfence\n{_restore}",
        )

    start = [_save]
    for i, reg in enumerate(regs):
        start.append(_read(i))
        start.append(f"mov {reg}, rax")
    start.append("lfence")
    start.append(_restore)
    end = [_save]
    for i, reg in enumerate(regs):
        end.append(_read(i))
        end.append(f"sub rax, {reg}")
        end.append(f"mov [r10 + {imm(8 * i)}], rax" if i else "mov [r10], rax")
    end.append(f"add r10, {imm(8 * len(events))}")
    end.append("lfence")
    end.append(_restore)
    return ("\n".join(start), "\n".join(end))


def patch_jmp(patch_addr, tramp_addr):
    rel = int(tramp_addr) - (int(patch_addr) + _PATCH_SIZE)
    if not -(2**31) <= rel < 2**31:
        raise ValueError(
            f"trampoline {tramp_addr:#x} out of rel32 range from {patch_addr:#x}"
        )
    return struct.pack("<Bi", _JMP_OP, rel)


def profile_ring_layout(n_events, slots=None):
    if slots is None:
        from ...cfg import perfconfig_scalar

        slots = perfconfig_scalar("profile", "buffer-size")
    capacity = 1
    while capacity < max(int(slots), 1):
        capacity <<= 1
    stride = 8 * (2 + max(int(n_events), 0))
    return {
        "magic": _TRACK_RING_MAGIC,
        "header_size": _TRACK_RING_HDR_SIZE,
        "head_off": _TRACK_RING_HEAD_OFF,
        "data_off": _TRACK_RING_DATA_OFF,
        "capacity": capacity,
        "stride": stride,
        "total": _TRACK_RING_DATA_OFF + capacity * stride,
        "mask": capacity - 1,
        "events_off": _TRACK_SLOT_EVENTS_OFF,
    }


def detour_patch_len(code, addr=0, need=_PATCH_SIZE):
    code = bytes(code or b"")
    if len(code) < int(need):
        raise _Undetourable(
            f"only {len(code)} bytes available at {int(addr):#x}, need {int(need)}"
        )
    md = disassembler()
    try:
        md.detail = True
    except Exception:
        pass
    insns = []
    try:
        raw = list(md.disasm(code, int(addr)))
    except Exception as ex:
        raise _Undetourable(f"cannot disassemble at {int(addr):#x}: {ex}") from ex
    total = 0
    for insn in raw:
        if insn.size <= 0:
            raise _Undetourable(f"zero-size insn at {int(addr):#x}")
        insns.append(insn)
        total += int(insn.size)
        if total >= int(need):
            break
    if total < int(need):
        raise _Undetourable(
            f"cannot cover {int(need)} bytes at {int(addr):#x} "
            f"(only {total} disassembled)"
        )
    return total, insns


def relocate_detour_bytes(orig_bytes, orig_addr, new_addr):
    orig_bytes = bytes(orig_bytes or b"")
    if not orig_bytes:
        return b""
    orig_addr, new_addr = int(orig_addr), int(new_addr)
    md = disassembler()
    try:
        md.detail = True
    except Exception:
        pass
    try:
        insns = list(md.disasm(orig_bytes, orig_addr))
    except Exception as ex:
        raise _Undetourable(f"cannot disassemble at {orig_addr:#x}: {ex}") from ex
    if not insns:
        return b""
    end = orig_addr + len(orig_bytes)

    def _direct_target(insn):
        try:
            operands = list(insn.operands or ())
        except Exception:
            return None
        for op in operands:
            try:
                if op.type == capstone.x86.X86_OP_IMM:
                    return int(op.imm)
            except Exception:
                continue
        return None

    sizes = [int(insn.size) for insn in insns]
    for i, insn in enumerate(insns):
        if not is_control_flow(insn) or _direct_target(insn) is None:
            continue
        if sizes[i] not in (2, 3, 5, 6):
            m = str(insn.mnemonic or "").strip().lower()
            if m in ("call", "jmp") or (m.startswith("j") and m != "jmp"):
                raise _Undetourable(
                    f"unsupported branch size {insn.size} at {insn.address:#x}"
                )

    for _ in range(len(insns) + 2):
        offsets, cur = [], 0
        for size in sizes:
            offsets.append(cur)
            cur += size
        old_to_new = {
            int(insn.address): new_addr + offsets[i] for i, insn in enumerate(insns)
        }
        changed = False
        for i, insn in enumerate(insns):
            if not is_control_flow(insn):
                continue
            target = _direct_target(insn)
            if target is None:
                continue
            internal = orig_addr <= target < end
            target_addr = old_to_new.get(target) if internal else target
            if internal and target_addr is None:
                raise _Undetourable(
                    f"branch at {insn.address:#x} targets the middle of an instruction"
                )
            size = sizes[i]
            disp = int(target_addr) - (new_addr + offsets[i] + size)
            if size in (2, 3):
                if -128 <= disp <= 127:
                    continue
                raw = bytes(orig_bytes[insn.address - orig_addr :][:size])
                if size == 2 and raw[:1] == b"\xeb":
                    sizes[i] = 5
                elif size == 2 and raw[:1] and 0x70 <= raw[0] <= 0x7F:
                    sizes[i] = 6
                else:
                    raise _Undetourable(
                        f"short branch at {insn.address:#x} out of range"
                    )
                changed = True
            elif size in (5, 6):
                if not -(2**31) <= disp < 2**31:
                    raise _Undetourable(f"branch at {insn.address:#x} out of range")
        if not changed:
            break
    else:
        raise _Undetourable("branch relocation did not converge")

    offsets, cur = [], 0
    for size in sizes:
        offsets.append(cur)
        cur += size
    old_to_new = {
        int(insn.address): new_addr + offsets[i] for i, insn in enumerate(insns)
    }
    out = bytearray()
    for i, insn in enumerate(insns):
        off = int(insn.address) - orig_addr
        size = int(insn.size)
        raw = bytes(orig_bytes[off : off + size])
        new_insn_addr = new_addr + len(out)
        rel = rip_relative(insn)
        if rel is None:
            if has_rip_memory(insn):
                raise _Undetourable(
                    f"cannot locate RIP displacement at {insn.address:#x}"
                )
        if rel is not None:
            if size < 5:
                raise _Undetourable(f"short RIP-relative insn at {insn.address:#x}")
            disp_off, disp_size, disp = rel
            if disp_size != 4 or disp_off is None or disp_off < 0:
                raise _Undetourable(f"cannot locate RIP disp at {insn.address:#x}")
            old_target = int(insn.address) + size + int(disp)
            internal = orig_addr <= old_target < end
            target = old_to_new.get(old_target) if internal else old_target
            if internal and target is None:
                raise _Undetourable(
                    f"RIP target at {insn.address:#x} is not an instruction"
                )
            new_disp = int(target) - (new_insn_addr + size)
            buf = bytearray(raw)
            try:
                buf[disp_off : disp_off + 4] = struct.pack("<i", new_disp)
            except struct.error as ex:
                raise _Undetourable(
                    f"RIP target out of range at {insn.address:#x}"
                ) from ex
            out += bytes(buf)
            continue

        target = _direct_target(insn) if is_control_flow(insn) else None
        if target is None:
            out += raw
            continue
        internal = orig_addr <= target < end
        target_addr = old_to_new.get(target) if internal else target
        if internal and target_addr is None:
            raise _Undetourable(
                f"branch at {insn.address:#x} targets the middle of an instruction"
            )
        new_size = sizes[i]
        if new_size == size:
            buf = bytearray(raw)
            if new_size in (2, 3):
                buf[new_size - 1] = (
                    int(target_addr) - (new_insn_addr + new_size)
                ) & 0xFF
            elif new_size in (5, 6):
                try:
                    struct.pack_into(
                        "<i",
                        buf,
                        new_size - 4,
                        int(target_addr) - (new_insn_addr + new_size),
                    )
                except struct.error as ex:
                    raise _Undetourable(
                        f"branch at {insn.address:#x} out of range"
                    ) from ex
            else:
                raise _Undetourable(
                    f"unsupported branch size {size} at {insn.address:#x}"
                )
            out += bytes(buf)
            continue
        try:
            out += _expand_short_branch(
                raw, int(target_addr) - (new_insn_addr + new_size)
            )
        except struct.error as ex:
            raise _Undetourable(f"branch at {insn.address:#x} out of range") from ex
    return bytes(out)


def build_profile_detour(
    point_id,
    events,
    indices,
    buf_base,
    tramp_addr,
    ret_addr,
    layout=None,
    orig_bytes=b"",
    save_flags=True,
    tid_off=None,
):
    events = list(events or [])
    indices = list(indices or [])
    layout = dict(layout or profile_ring_layout(len(events)))
    tramp_addr, ret_addr = int(tramp_addr), int(ret_addr)
    fixed = bytes(orig_bytes or b"")
    prefix = bytes(
        assemble(
            "\n".join(
                _detour_prefix_lines(
                    point_id, events, indices, buf_base, layout, save_flags, tid_off
                )
            ),
            tramp_addr,
        )
    )
    exec_addr = tramp_addr + len(prefix)
    return (
        bytes(prefix) + fixed + bytes(_assemble_jmp(exec_addr + len(fixed), ret_addr))
    )


def build_profile_detour_raw(
    point_id,
    events,
    indices,
    buf_base,
    tramp_addr,
    patch_addr,
    patch_len,
    live_bytes,
    layout=None,
    save_flags=True,
    tid_off=None,
):
    events = list(events or [])
    indices = list(indices or [])
    layout = dict(layout or profile_ring_layout(len(events)))
    tramp_addr, patch_addr, patch_len = int(tramp_addr), int(patch_addr), int(patch_len)
    lines = _detour_prefix_lines(
        point_id, events, indices, buf_base, layout, save_flags, tid_off
    )
    exec_addr = tramp_addr + _prefix_len(lines, tramp_addr)
    fixed = relocate_detour_bytes(bytes(live_bytes)[:patch_len], patch_addr, exec_addr)
    return build_profile_detour(
        point_id,
        events,
        indices,
        buf_base,
        tramp_addr,
        patch_addr + patch_len,
        layout,
        fixed,
        save_flags=save_flags,
        tid_off=tid_off,
    )


def build_profile_func_entry(
    point_id,
    events,
    indices,
    buf_base,
    tramp_addr,
    ret_addr,
    layout=None,
    orig_bytes=b"",
    shadow_top=0,
    exit_addr=0,
    tid_off=None,
):
    events = list(events or [])
    indices = list(indices or [])
    layout = dict(layout or profile_ring_layout(len(events)))
    tramp_addr, ret_addr = int(tramp_addr), int(ret_addr)
    fixed = bytes(orig_bytes or b"")
    prefix = bytes(
        assemble(
            "\n".join(
                _func_entry_prefix_lines(
                    point_id,
                    events,
                    indices,
                    buf_base,
                    layout,
                    shadow_top,
                    exit_addr,
                    tid_off,
                )
            ),
            tramp_addr,
        )
    )
    exec_addr = tramp_addr + len(prefix)
    return (
        bytes(prefix) + fixed + bytes(_assemble_jmp(exec_addr + len(fixed), ret_addr))
    )


def build_profile_func_entry_raw(
    point_id,
    events,
    indices,
    buf_base,
    tramp_addr,
    patch_addr,
    patch_len,
    live_bytes,
    layout=None,
    shadow_top=0,
    exit_addr=0,
    tid_off=None,
):
    events = list(events or [])
    indices = list(indices or [])
    layout = dict(layout or profile_ring_layout(len(events)))
    tramp_addr, patch_addr, patch_len = int(tramp_addr), int(patch_addr), int(patch_len)
    lines = _func_entry_prefix_lines(
        point_id, events, indices, buf_base, layout, shadow_top, exit_addr, tid_off
    )
    exec_addr = tramp_addr + _prefix_len(lines, tramp_addr)
    fixed = relocate_detour_bytes(bytes(live_bytes)[:patch_len], patch_addr, exec_addr)
    return build_profile_func_entry(
        point_id,
        events,
        indices,
        buf_base,
        tramp_addr,
        patch_addr + patch_len,
        layout,
        fixed,
        shadow_top=shadow_top,
        exit_addr=exit_addr,
        tid_off=tid_off,
    )


def build_profile_func_exit(
    point_id,
    events,
    indices,
    buf_base,
    tramp_addr,
    layout=None,
    shadow_top=0,
    tid_off=None,
):

    events = list(events or [])
    indices = list(indices or [])
    layout = dict(layout or profile_ring_layout(len(events)))
    tramp_addr = int(tramp_addr)
    lines = [f"lea rsp, [rsp-{int(_RED_ZONE)}]"]
    lines += _profile_record_lines(point_id, events, indices, buf_base, layout, tid_off)
    lines += [
        "pop r11",
        "pop rdx",
        "pop rcx",
        "pop rax",
    ]
    if tid_off is None:
        store_off = int(_RED_ZONE) + 16 - 8
        lines += [
            "push rcx",
            "push r11",
            f"movabs rcx, 0x{int(shadow_top) & 0xFFFFFFFFFFFFFFFF:x}",
            "mov r11, [rcx]",
            "mov r11, [r11-8]",
            "sub qword ptr [rcx], 8",
            f"mov [rsp+{int(store_off)}], r11",
            "mov r11, [rsp]",
            "mov rcx, [rsp+8]",
            "lea rsp, [rsp+16]",
            f"lea rsp, [rsp+{int(_RED_ZONE)}]",
            "jmp qword ptr [rsp-8]",
        ]
    else:
        try:
            toff = int(tid_off) & 0xFFFFFFFF
        except (TypeError, ValueError):
            toff = 0
        tops = int(shadow_top) & 0xFFFFFFFFFFFFFFFF
        store_off = int(_RED_ZONE) + 32 - 8
        lines += [
            "push rax",
            "push rcx",
            "push rdx",
            "push r11",
            f"mov eax, dword ptr fs:[0x{toff:x}]",
            f"and eax, 0x{int(_SHADOW_MASK):x}",
            f"movabs rcx, 0x{tops:x}",
            "mov r11, [rcx+rax*8]",
            "mov r11, [r11-8]",
            "sub qword ptr [rcx+rax*8], 8",
            f"mov [rsp+{int(store_off)}], r11",
            "mov r11, [rsp]",
            "mov rdx, [rsp+8]",
            "mov rcx, [rsp+16]",
            "mov rax, [rsp+24]",
            "lea rsp, [rsp+32]",
            f"lea rsp, [rsp+{int(_RED_ZONE)}]",
            "jmp qword ptr [rsp-8]",
        ]
    return bytes(assemble("\n".join(lines), tramp_addr))


def is_branch_mnemonic(mnemonic):
    m = _mnemonic(mnemonic)
    return m in ("call", "jmp") or m.startswith("j") or m.startswith("loop")


def is_return_mnemonic(mnemonic):
    return _mnemonic_in(
        mnemonic, ("ret", "retf", "retn", "retq", "iret", "iretd", "iretq")
    )


def is_branch(mnemonic):
    m = _mnemonic(mnemonic)
    return m not in ("call", "callq") and is_branch_mnemonic(m)


def is_terminator(mnemonic):
    m = _mnemonic(mnemonic)
    return (
        is_return_mnemonic(m)
        or is_unconditional_jump(m)
        or m in ("hlt", "ud2", "int3", "sysret", "sysretq")
    )


def branch_target(mnemonic, operand):
    if not is_branch(mnemonic):
        return None
    text = str(operand or "").strip()
    if not text or any(char in text for char in "[]*%"):
        return None
    match = re.search(r"\.L([0-9a-fA-F]+)$", text)
    if match:
        return int(match.group(1), 16)
    match = re.match(r"^(?:0x)?([0-9a-fA-F]+)$", text)
    if match:
        try:
            return int(match.group(1), 16)
        except ValueError:
            return None
    return None


def branch_imm_targets(insn):
    if not is_branch_mnemonic(insn.mnemonic):
        return ()
    out = []
    try:
        operands = insn.operands
    except Exception:
        return ()
    for op in operands:
        try:
            if op.type == capstone.x86.X86_OP_IMM:
                out.append(int(op.imm))
        except Exception:
            continue
    return out


def mem_refs(insn):
    out = []
    try:
        operands = insn.operands
    except Exception:
        return ()
    for op in operands:
        try:
            if op.type != capstone.x86.X86_OP_MEM:
                continue
            base, index, disp = op.mem.base, op.mem.index, int(op.mem.disp)
            try:
                segment = int(op.mem.segment)
            except Exception:
                segment = 0
        except Exception:
            continue
        if base == capstone.x86.X86_REG_RIP:
            out.append(int(insn.address) + int(insn.size) + disp)
        elif not base and not index and not segment:
            out.append(disp & 0xFFFFFFFFFFFFFFFF)
    return tuple(out)


def immediate_refs(insn):
    out = []
    try:
        operands = insn.operands
    except Exception:
        return ()
    for op in operands:
        try:
            if op.type != capstone.x86.X86_OP_IMM:
                continue
            size = int(op.size)
            value = int(op.imm) & _ADDR_MASK
        except Exception:
            continue
        if size >= 4:
            out.append(value)
    return tuple(out)


def branch_label(addr):
    return f".L{int(addr):x}"


def cond_branch_analysis(insns):
    insn_list = list(insns or ())
    jcc = None
    counter_branch = False
    for insn in insn_list:
        m = str(insn.mnemonic).strip().lower()
        if m.startswith("loop") or m in ("jcxz", "jecxz", "jrcxz"):
            jcc = insn
            counter_branch = True
        elif m.startswith("j") and m != "jmp":
            jcc = insn
            counter_branch = False
    if jcc is None or not insn_list:
        return set(), []
    if counter_branch:
        return {"rcx"}, []

    def _written(insn):
        out = set()
        try:
            ops = insn.operands or ()
        except Exception:
            ops = ()
        for op in ops:
            try:
                is_write = bool(op.access & capstone.CS_AC_WRITE)
                is_read = op.type == capstone.x86.X86_OP_REG
            except Exception:
                continue
            if is_write and is_read:
                try:
                    nm = insn.reg_name(op.reg)
                except Exception:
                    nm = None
                if nm:
                    out.add(_canonical_reg(nm))
        return out

    def _read_regs(insn):
        regs = set()
        mems = []
        try:
            ops = insn.operands or ()
        except Exception:
            ops = ()
        for op in ops:
            try:
                otype = op.type
                acc = op.access
            except Exception:
                otype, acc = None, None
            if otype == capstone.x86.X86_OP_MEM:
                base = index = 0
                scale, disp = 1, 0
                try:
                    base, index = op.mem.base, op.mem.index
                    scale, disp = op.mem.scale, op.mem.disp
                except Exception:
                    pass
                for code in (base, index):
                    if code:
                        try:
                            nm = insn.reg_name(code)
                        except Exception:
                            nm = None
                        if nm:
                            regs.add(_canonical_reg(nm))
                mems.append((base, index, scale, disp))
            elif otype == capstone.x86.X86_OP_REG:
                try:
                    nm = insn.reg_name(op.reg)
                    reads = acc is None or bool(acc & capstone.CS_AC_READ)
                except Exception:
                    nm, reads = None, True
                if nm and reads:
                    regs.add(_canonical_reg(nm))
        return regs, mems

    flag_idx = None
    for i in range(len(insn_list) - 1, -1, -1):
        if insn_list[i] is jcc:
            continue
        if insn_list[i].mnemonic in _FLAG_WRITERS:
            flag_idx = i
            break
    regs = set()
    mems = []
    if flag_idx is None:
        for insn in insn_list:
            r, m = _read_regs(insn)
            regs |= r
            mems.extend(m)
        return regs, mems
    r, m = _read_regs(insn_list[flag_idx])
    regs |= r
    mems.extend(m)
    need = set(r)
    for j in range(flag_idx - 1, -1, -1):
        if not need:
            break
        insn = insn_list[j]
        if not _written(insn) & need:
            continue
        r2, m2 = _read_regs(insn)
        regs |= r2
        mems.extend(m2)
        need |= r2
    return regs, mems


class Unrelocatable(ValueError):
    pass


def call_native_asm(addr):
    return "; ".join(
        (
            *_NATIVE_ARG_SCRATCH,
            f"mov r11, {int(addr):#x}",
            "sub rsp, 8",
            "call r11",
            "add rsp, 8",
            "ret",
        )
    )


def call_buffered(code_addr):
    fn = ctypes.CFUNCTYPE(ctypes.c_long)(int(code_addr))
    return int(fn())


def pack_pointer(value):
    return struct.pack("<Q", int(value) & _ADDR_MASK)


def unpack_pointer(data, at=0):
    return int.from_bytes(bytes(data)[int(at) : int(at) + _POINTER_SIZE], "little")


def read_pointer_at(address):
    return ctypes.c_uint64.from_address(int(address)).value


def write_pointer_at(address, value):
    ctypes.c_uint64.from_address(int(address)).value = int(value) & _ADDR_MASK


def elf_relocation_constants():
    return {
        "R_X86_64_64": _R_X86_64_64,
        "R_X86_64_COPY": _R_X86_64_COPY,
        "R_X86_64_GLOB_DAT": _R_X86_64_GLOB_DAT,
        "R_X86_64_JUMP_SLOT": _R_X86_64_JUMP_SLOT,
        "R_X86_64_RELATIVE": _R_X86_64_RELATIVE,
        "R_X86_64_IRELATIVE": _R_X86_64_IRELATIVE,
    }


def relative_relocation_type():
    return _R_X86_64_RELATIVE


def relocation_kind(rel_type):
    try:
        rel_type = int(rel_type)
    except (TypeError, ValueError):
        return None
    if rel_type == _R_X86_64_RELATIVE:
        return "relative"
    if rel_type in (_R_X86_64_64, _R_X86_64_GLOB_DAT, _R_X86_64_JUMP_SLOT):
        return "absolute"
    if rel_type == _R_X86_64_COPY:
        return "copy"
    if rel_type == _R_X86_64_IRELATIVE:
        return "irelative"
    return None


def validate_elf(header, path):
    machine = str(header["e_machine"])
    elf_class = str(header["e_ident"]["EI_CLASS"])
    if machine != _ELF_MACHINE or elf_class != _ELF_CLASS:
        raise ValueError(
            f"unsupported ELF architecture {machine}/{elf_class} in {path!r}; "
            f"perf optimize supports {_ELF_ARCH_LABEL} ELF binaries only"
        )


def signed_rax(rax):
    rax = int(rax) & _ADDR_MASK
    return rax - (1 << 64) if rax >= (1 << 63) else rax


def _syscall_trap_bytes():
    return _SYSCALL_OP + _INT3_OP + _SYSCALL_TRAP_TAIL


def _set_syscall_regs(regs, nr, args):
    setattr(regs, _SYSCALL_NR_REGISTER, int(nr) & _ADDR_MASK)
    for name, value in zip(_SYSCALL_ARG_REGS, args):
        setattr(regs, name, int(value) & _ADDR_MASK)


def remote_syscall(
    pid,
    nr,
    rdi=0,
    rsi=0,
    rdx=0,
    r10=0,
    r8=0,
    r9=0,
    anchor=None,
    *,
    getregs,
    setregs,
    read_mem,
    write_mem,
    cont,
    waitpid,
):
    regs = getregs(pid)
    saved_regs = UserRegs()
    ctypes.memmove(ctypes.byref(saved_regs), ctypes.byref(regs), ctypes.sizeof(regs))
    scratch = int(anchor) if anchor is not None else int(read_ip(regs))
    saved_code = read_mem(pid, scratch, _SYSCALL_TRAP_SIZE)
    write_mem(pid, scratch, _syscall_trap_bytes())
    _set_syscall_regs(regs, nr, (rdi, rsi, rdx, r10, r8, r9))
    write_ip(regs, scratch)
    setregs(pid, regs)
    cont(pid)
    waitpid(pid)
    out = getregs(pid)
    rax = int(getattr(out, _SYSCALL_NR_REGISTER))
    write_mem(pid, scratch, saved_code)
    setregs(pid, saved_regs)
    return rax


def remote_mmap(
    pid,
    size,
    fd=-1,
    shared=False,
    hint=0,
    anchor=None,
    *,
    getregs,
    setregs,
    read_mem,
    write_mem,
    cont,
    waitpid,
):
    size = int((int(size) + 0xFFF) & ~0xFFF)
    regs = getregs(pid)
    saved_regs = UserRegs()
    ctypes.memmove(ctypes.byref(saved_regs), ctypes.byref(regs), ctypes.sizeof(regs))
    scratch = int(anchor) if anchor is not None else int(read_ip(regs))
    saved_code = read_mem(pid, scratch, _SYSCALL_TRAP_SIZE)
    write_mem(pid, scratch, _syscall_trap_bytes())
    prot = mmap.PROT_READ | mmap.PROT_WRITE | mmap.PROT_EXEC
    flags = (mmap.MAP_SHARED if shared else mmap.MAP_PRIVATE) | mmap.MAP_ANONYMOUS
    if shared and int(fd) >= 0:
        flags = mmap.MAP_SHARED
        r8 = int(fd)
    else:
        r8 = _ADDR_MASK
    _set_syscall_regs(regs, _NR_MMAP, (int(hint), size, prot, flags, r8, 0))
    write_ip(regs, scratch)
    setregs(pid, regs)
    cont(pid)
    waitpid(pid)
    out = getregs(pid)
    addr = int(getattr(out, _SYSCALL_NR_REGISTER))
    write_mem(pid, scratch, saved_code)
    setregs(pid, saved_regs)
    if addr <= 0 or addr > 0xFFFFFFFFFFFF:
        raise OSError(f"remote mmap failed: {addr:#x}")
    return addr


def process_stack_top(base, size, align=_STACK_ENTRY_ALIGN):
    align = int(align)
    if align < 1 or (align & (align - 1)):
        raise ValueError(f"stack align must be a power of two >= 1, got {align!r}")
    base_i, size_i = int(base), int(size)
    if size_i <= 0 or align > size_i:
        raise ValueError(f"stack align {align} must not exceed stack size {size_i}")
    top = (base_i + size_i - _STACK_ENTRY_ALIGN) & ~(align - 1)
    if top < base_i or top > base_i + size_i - _STACK_ENTRY_ALIGN:
        raise ValueError(
            f"stack align {align} does not fit inside stack "
            f"{base_i:#x}..{base_i + size_i:#x}"
        )
    return top


def entry_sp(top, gap=0):
    return ((int(top) - int(gap) + _POINTER_SIZE) & ~(_STACK_ENTRY_ALIGN - 1)) | (
        _POINTER_SIZE
    )


def layout_hazard(code, in_image, md=None):
    md = md or disassembler()
    try:
        md.detail = True
    except Exception:
        pass
    for insn in md.disasm(bytes(code or b""), 0):
        raw = bytes(insn.bytes)
        body = _opcode_body(raw)
        if body[:1] in _ABS_MOV_OPCODES:
            return True
        if len(body) >= 2 and 0x40 <= body[0] <= 0x4F and body[1:2] in _ABS_MOV_OPCODES:
            return True
        try:
            groups = set(insn.groups)
        except Exception:
            groups = set()
        flow = (
            capstone.x86.X86_GRP_CALL in groups or capstone.x86.X86_GRP_JUMP in groups
        )
        try:
            operands = insn.operands
        except Exception:
            continue
        for op in operands:
            try:
                otype = op.type
            except Exception:
                continue
            if otype == capstone.x86.X86_OP_MEM:
                try:
                    base = int(op.mem.base)
                    segment = int(op.mem.segment)
                    disp = int(op.mem.disp) & _ADDR_MASK
                except Exception:
                    continue
                if not base and not segment and in_image(disp):
                    return True
                continue
            if flow:
                continue
            if otype != capstone.x86.X86_OP_IMM:
                continue
            try:
                size = int(op.size)
                val = int(op.imm) & _ADDR_MASK
            except Exception:
                continue
            if size >= 4 and in_image(val):
                return True
    return False


def relocate_code(code, base, orig_base, resolve, span=None, md=None):
    md = md or disassembler()
    try:
        md.detail = True
    except Exception:
        pass
    base = int(base)
    orig_base = int(orig_base)
    fs, fe = span if span else (0, 0)
    out = bytearray(code or b"")
    for insn in md.disasm(bytes(code or b""), orig_base):
        off = insn.address - orig_base
        try:
            operands = list(insn.operands)
        except Exception as exc:
            raise Unrelocatable() from exc
        for op in operands:
            try:
                is_mem = op.type == capstone.x86.X86_OP_MEM
                rip_base = op.mem.base == capstone.x86.X86_REG_RIP
            except Exception:
                continue
            if not (is_mem and rip_base):
                continue
            if insn.size < 5 or off + insn.size > len(out):
                raise Unrelocatable()
            rel = rip_relative(insn)
            if rel is None:
                raise Unrelocatable()
            disp_off, disp_size, _ = rel
            if disp_size != 4 or off + disp_off + 4 > len(out):
                raise Unrelocatable()
            disp = struct.unpack("<i", bytes(out[off + disp_off : off + disp_off + 4]))[
                0
            ]
            try:
                new_tgt = resolve(insn.address + insn.size + disp - orig_base + fs)
            except ValueError as e:
                raise Unrelocatable() from e
            try:
                out[off + disp_off : off + disp_off + 4] = struct.pack(
                    "<i", new_tgt - (base + off + insn.size)
                )
            except struct.error as e:
                raise Unrelocatable() from e
        if is_control_flow(insn):
            if not operands:
                continue
            try:
                direct = operands[0].type == capstone.x86.X86_OP_IMM
            except Exception:
                continue
            if not direct:
                continue
            try:
                tgt_rt = int(operands[0].imm)
            except Exception as exc:
                raise Unrelocatable() from exc
            tgt_file = tgt_rt - orig_base + fs
            if not fs <= tgt_file < fe:
                try:
                    new_tgt = resolve(tgt_file)
                except ValueError as e:
                    raise Unrelocatable() from e
                new_disp = new_tgt - (base + off + insn.size)
                if insn.size in (2, 3):
                    if not -128 <= new_disp <= 127:
                        raise Unrelocatable()
                    out[off + insn.size - 1] = new_disp & 0xFF
                elif insn.size in (5, 6):
                    try:
                        out[off + insn.size - 4 : off + insn.size] = struct.pack(
                            "<i", new_disp
                        )
                    except struct.error as e:
                        raise Unrelocatable() from e
                else:
                    raise Unrelocatable()
    return bytes(out)


def _pack_rel32(value):
    try:
        return struct.pack("<i", int(value))
    except struct.error as e:
        raise Unrelocatable() from e


def relocate_code_stretch(code, base, orig_base, resolve, span=None, md=None):
    md = md or disassembler()
    try:
        md.detail = True
    except Exception:
        pass
    base = int(base)
    orig_base = int(orig_base)
    fs, fe = span if span else (0, 0)
    raw_code = bytes(code or b"")
    insns = list(md.disasm(raw_code, orig_base))
    if not insns:
        raise Unrelocatable()
    covered = 0
    for insn in insns:
        covered += int(insn.size)
    if covered != len(raw_code):
        raise Unrelocatable()
    encodings = []
    new_sizes = []
    for insn in insns:
        raw = bytes(insn.bytes)
        flow = is_control_flow(insn)
        op = None
        direct = False
        if flow:
            try:
                operands = list(insn.operands or ())
                op = operands[0] if operands else None
                direct = op is not None and op.type == capstone.x86.X86_OP_IMM
            except Exception:
                direct = False
        expand = None
        new_size = len(raw)
        if flow and direct and len(raw) == 2:
            if raw[0] == 0xEB:
                expand = "jmp"
                new_size = 5
            elif 0x70 <= raw[0] <= 0x7F:
                expand = "jcc"
                new_size = 6
        elif flow and direct and len(raw) in (5, 6):
            new_size = len(raw)
        elif flow and direct and len(raw) == 2 and 0xE0 <= raw[0] <= 0xE3:
            pass
        elif flow and direct:
            raise Unrelocatable()
        encodings.append((raw, expand, flow, direct, op))
        new_sizes.append(new_size)
    new_offsets = []
    cursor = 0
    for size in new_sizes:
        new_offsets.append(cursor)
        cursor += size
    out = bytearray(cursor)
    offsets = [0] * len(raw_code)
    for index, insn in enumerate(insns):
        old_off = int(insn.address - orig_base)
        new_off = new_offsets[index]
        raw, _expand, _flow, _direct, _op = encodings[index]
        new_off_len = new_sizes[index]
        out[new_off : new_off + min(len(raw), new_off_len)] = raw[:new_off_len]
        for j in range(len(raw)):
            if 0 <= old_off + j < len(offsets):
                offsets[old_off + j] = new_off + min(j, new_off_len - 1)

    def target_runtime(target_old_rt):
        target_old_rt = int(target_old_rt)
        target_file = target_old_rt - orig_base + fs
        old_off = target_old_rt - orig_base
        if fs <= target_file < fe and 0 <= old_off < len(offsets):
            return base + offsets[old_off]
        try:
            return int(resolve(target_file))
        except Exception as e:
            raise Unrelocatable() from e

    for index, insn in enumerate(insns):
        old_off = int(insn.address - orig_base)
        new_off = new_offsets[index]
        raw, expand, flow, direct, op = encodings[index]
        new_len = new_sizes[index]
        try:
            rel = rip_relative(insn)
        except Exception:
            rel = None
        if rel is not None:
            disp_off, disp_size, disp = rel
            if disp_size != 4 or disp_off < 0 or disp_off + 4 > new_len:
                raise Unrelocatable()
            try:
                target_old_rt = int(insn.address) + int(insn.size) + int(disp)
                new_target = target_runtime(target_old_rt)
                new_disp = new_target - (base + new_off + new_len)
                out[new_off + disp_off : new_off + disp_off + 4] = _pack_rel32(new_disp)
            except Unrelocatable:
                raise
            except Exception as e:
                raise Unrelocatable() from e
        if not (flow and direct and op is not None):
            continue
        try:
            target_old_rt = int(op.imm)
        except Exception as e:
            raise Unrelocatable() from e
        new_target = target_runtime(target_old_rt)
        if expand == "jcc":
            cc = raw[0] & 0x0F
            out[new_off : new_off + 2] = bytes((0x0F, 0x80 + cc))
            new_disp = new_target - (base + new_off + 6)
            out[new_off + 2 : new_off + 6] = _pack_rel32(new_disp)
        elif expand == "jmp":
            out[new_off] = 0xE9
            new_disp = new_target - (base + new_off + 5)
            out[new_off + 1 : new_off + 5] = _pack_rel32(new_disp)
        elif len(raw) == 2:
            new_disp = new_target - (base + new_off + 2)
            if not -128 <= new_disp <= 127:
                raise Unrelocatable()
            out[new_off + 1] = new_disp & 0xFF
        elif len(raw) in (5, 6):
            new_disp = new_target - (base + new_off + new_len)
            out[new_off + new_len - 4 : new_off + new_len] = _pack_rel32(new_disp)
        else:
            raise Unrelocatable()
    return bytes(out), offsets


def optimal_nops(size):
    size = int(size)
    if size <= 0:
        return b""
    out = bytearray()
    while len(out) < size:
        remaining = size - len(out)
        chunk = min(remaining, _MAX_NOP)
        if remaining == 10:
            chunk = 5
        out.extend(_NOP_PATTERNS[chunk])
    return bytes(out)


def nop_bytes(size):
    return _NOP_OP * max(int(size), 0)


def fill_bytes(size):
    return bytes([_FILL_BYTE]) * max(int(size), 0)


def is_fill_bytes(raw):
    raw = bytes(raw or b"")
    return bool(raw) and raw == bytes([_FILL_BYTE]) * len(raw)


def is_padding_insn(insn):
    try:
        if str(getattr(insn, "mnemonic", "") or "").startswith(("nop", "int3")):
            return True
    except Exception:
        pass
    try:
        return set(bytes(insn.bytes)) <= _PADDING_BYTES
    except Exception:
        return False


def detailed_disassembler():
    md = disassembler()
    try:
        md.detail = True
    except Exception:
        pass
    return md


def block_insns(block):
    return list(block.capstone.insns)


def is_call(insn):
    try:
        return capstone.x86.X86_GRP_CALL in set(insn.groups or ())
    except Exception:
        return False


def is_jump(insn):
    try:
        groups = set(insn.groups or ())
        if capstone.x86.X86_GRP_CALL in groups:
            return False
        return (
            capstone.x86.X86_GRP_JUMP in groups
            or capstone.x86.X86_GRP_BRANCH_RELATIVE in groups
        )
    except Exception:
        return False


def is_control_flow(insn):
    return is_call(insn) or is_jump(insn)


_FAULT_MNEMONICS = frozenset(
    {
        "div",
        "hlt",
        "idiv",
        "int",
        "int1",
        "int3",
        "syscall",
        "sysenter",
        "sysexit",
        "sysexitq",
        "sysret",
        "sysretq",
        "ud0",
        "ud1",
        "ud2",
        "xabort",
    }
)


def _mnemonic_base(mnemonic):
    parts = str(mnemonic or "").strip().lower().split()
    return parts[-1] if parts else ""


def _insn_operand_memory(insn):
    try:
        operands = list(insn.operands or ())
    except Exception:
        return True
    mem_type = int(capstone.x86.X86_OP_MEM)
    for op in operands:
        try:
            if int(getattr(op, "type", -1)) == mem_type:
                return True
        except Exception:
            return True
    return False


def _decode_complete(raw, base):
    try:
        data = bytes(raw)
        addr = int(base)
    except Exception:
        return None
    if not data:
        return None
    try:
        insns = list(detailed_disassembler().disasm(data, addr))
    except Exception:
        return None
    if not insns:
        return None
    try:
        covered = sum(int(getattr(insn, "size", 0) or 0) for insn in insns)
    except Exception:
        return None
    if covered != len(data):
        return None
    return insns


@functools.cache
def _asm_features_cached(blob, base):
    features = {
        "calls": False,
        "branches": False,
        "memory": False,
        "fault": False,
        "call_targets": [],
        "jump_targets": [],
    }
    call_targets = []
    jump_targets = []
    try:
        insns = detailed_disassembler().disasm(bytes(blob), int(base))
    except Exception:
        return features
    for insn in insns:
        mnemonic = str(getattr(insn, "mnemonic", "") or "").lower()
        base_mnemonic = _mnemonic_base(mnemonic)
        if base_mnemonic in _FAULT_MNEMONICS:
            features["fault"] = True
        if is_call(insn):
            features["calls"] = True
            target = immediate_target(insn)
            if target is not None and target not in call_targets:
                call_targets.append(int(target))
        elif is_jump(insn) or is_branch_mnemonic(base_mnemonic):
            features["branches"] = True
            target = immediate_target(insn)
            if target is not None and target not in jump_targets:
                jump_targets.append(int(target))
        if (
            base_mnemonic not in _MEMORY_FREE_OPERAND_MNEMONICS
            and _insn_operand_memory(insn)
        ) or base_mnemonic in _IMPLICIT_MEMORY_MNEMONICS:
            features["memory"] = True
    features["call_targets"] = call_targets
    features["jump_targets"] = jump_targets
    return features


def asm_features(blob, base=0):
    try:
        cached = _asm_features_cached(bytes(blob), int(base))
    except Exception:
        cached = {
            "calls": False,
            "branches": False,
            "memory": False,
            "fault": False,
            "call_targets": [],
            "jump_targets": [],
        }
    return {
        **cached,
        "call_targets": list(cached["call_targets"]),
        "jump_targets": list(cached["jump_targets"]),
    }


_CONTROL_FAULT_MNEMONICS = frozenset(
    {
        "hlt",
        "int",
        "int1",
        "int3",
        "syscall",
        "sysenter",
        "sysexit",
        "sysexitq",
        "sysret",
        "sysretq",
        "ud0",
        "ud1",
        "ud2",
        "xabort",
    }
)


def prune_features(blob, base=0):
    try:
        raw = bytes(blob or b"")
        addr = int(base)
    except Exception:
        return None
    insns = _decode_complete(raw, addr)
    if insns is None:
        return None
    branches = False
    memory = False
    for insn in insns:
        mnemonic = str(getattr(insn, "mnemonic", "") or "").lower()
        base_mnemonic = _mnemonic_base(mnemonic)
        if (
            is_call(insn)
            or is_jump(insn)
            or is_return_mnemonic(base_mnemonic)
            or base_mnemonic in _CONTROL_FAULT_MNEMONICS
            or is_branch_mnemonic(base_mnemonic)
        ):
            branches = True
        if (
            base_mnemonic not in _MEMORY_FREE_OPERAND_MNEMONICS
            and _insn_operand_memory(insn)
        ) or base_mnemonic in _IMPLICIT_MEMORY_MNEMONICS:
            memory = True
        if (
            base_mnemonic in _STATEFUL_MNEMONICS
            and base_mnemonic not in _NON_MEMORY_STATEFUL_MNEMONICS
        ):
            memory = True
        if is_jump(insn) or is_branch_mnemonic(base_mnemonic):
            target = immediate_target(insn)
            if target is None or not addr <= int(target) < addr + len(raw):
                memory = True
    return {"branches": branches, "memory": memory}


def range_prune_features(project, start, end):
    try:
        start = int(start)
        end = int(end)
        if end <= start:
            return None
        raw = bytes(project.loader.memory.load(start, end - start))
    except Exception:
        return None
    insns = _decode_complete(raw, start)
    if insns is None:
        return None
    branches = False
    memory = False
    for insn in insns:
        mnemonic = str(getattr(insn, "mnemonic", "") or "").lower()
        base_mnemonic = _mnemonic_base(mnemonic)
        if is_call(insn) or base_mnemonic.startswith("call"):
            branches = True
            memory = True
            continue
        if is_return_mnemonic(base_mnemonic):
            continue
        if (
            is_jump(insn)
            or is_branch_mnemonic(base_mnemonic)
            or base_mnemonic == "xbegin"
        ):
            branches = True
            target = immediate_target(insn)
            if target is None or not start <= int(target) < end:
                memory = True
        if base_mnemonic in _CONTROL_FAULT_MNEMONICS:
            branches = True
        if (
            base_mnemonic not in _MEMORY_FREE_OPERAND_MNEMONICS
            and _insn_operand_memory(insn)
        ) or base_mnemonic in _IMPLICIT_MEMORY_MNEMONICS:
            memory = True
        if (
            base_mnemonic in _STATEFUL_MNEMONICS
            and base_mnemonic not in _NON_MEMORY_STATEFUL_MNEMONICS
            and base_mnemonic not in _STACK_ONLY_MNEMONICS
        ):
            memory = True
    return {"branches": branches, "memory": memory}


def range_features(project, start, end):
    try:
        blob = project.loader.memory.load(int(start), max(1, int(end) - int(start)))
    except Exception:
        return {
            "calls": False,
            "branches": False,
            "memory": False,
            "fault": False,
            "call_targets": [],
            "jump_targets": [],
        }
    return asm_features(blob, start)


def repeat_safe_info_range(project, start, end):
    try:
        start = int(start)
        end = int(end)
        if end <= start:
            return {"safe": False, "inputs": []}
        blob = project.loader.memory.load(start, end - start)
    except Exception:
        return {"safe": False, "inputs": []}
    return repeat_safe_info_blob(blob, start)


def repeat_safe_range(project, start, end):
    return bool(repeat_safe_info_range(project, start, end).get("safe"))


def range_has_calls(project, start, end):
    return bool(range_features(project, start, end).get("calls"))


def range_call_targets(project, start, end):
    return tuple(range_features(project, start, end).get("call_targets") or ())


def range_jump_targets(project, start, end):
    return tuple(range_features(project, start, end).get("jump_targets") or ())


def is_immediate_operand(operand):
    try:
        return operand.type == capstone.x86.X86_OP_IMM
    except Exception:
        return False


def immediate_target(insn):
    if not is_control_flow(insn):
        return None
    try:
        operands = list(insn.operands or ())
    except Exception:
        return None
    for op in operands:
        try:
            if op.type == capstone.x86.X86_OP_IMM:
                return int(op.imm)
        except Exception:
            continue
    return None


def rip_relative(insn):
    try:
        operands = list(insn.operands or ())
    except Exception:
        return None
    size = int(insn.size)
    for op in operands:
        try:
            if op.type != capstone.x86.X86_OP_MEM:
                continue
            if op.mem.base != capstone.x86.X86_REG_RIP:
                continue
        except Exception:
            continue
        disp_off = None
        try:
            disp_off = int(insn.encoding.disp_offset)
        except Exception:
            disp_off = None
        try:
            disp = int(op.mem.disp)
        except Exception:
            continue
        if disp_off is None or disp_off < 0 or disp_off + 4 > size:
            raw = bytes(getattr(insn, "bytes", b"") or b"")
            hits = [
                off
                for off in range(max(0, len(raw) - 3))
                if struct.unpack_from("<i", raw, off)[0] == disp
            ]
            if len(hits) != 1:
                return None
            disp_off = hits[0]
        if disp_off < 0 or disp_off + 4 > size:
            return None
        return disp_off, 4, disp
    return None


def has_rip_memory(insn):
    try:
        operands = list(insn.operands or ())
    except Exception:
        return False
    for op in operands:
        try:
            if (
                op.type == capstone.x86.X86_OP_MEM
                and op.mem.base == capstone.x86.X86_REG_RIP
            ):
                return True
        except Exception:
            continue
    return False


def patch_branch(blob, offset, size, displacement):
    offset = int(offset)
    size = int(size)
    displacement = int(displacement)
    if offset < 0 or size <= 0 or offset + size > len(blob):
        return False
    if size in (2, 3):
        if not -128 <= displacement <= 127:
            return False
        blob[offset + size - 1] = displacement & 0xFF
        return True
    if size in (5, 6):
        if not -(2**31) <= displacement < 2**31:
            return False
        struct.pack_into("<i", blob, offset + size - 4, displacement)
        return True
    return False


def has_jump_table(blob, base):
    indexed_memory = False
    for insn in detailed_disassembler().disasm(bytes(blob), int(base)):
        try:
            operands = list(insn.operands or ())
        except Exception:
            operands = []
        for op in operands:
            try:
                if op.type == capstone.x86.X86_OP_MEM and op.mem.index:
                    indexed_memory = True
            except Exception:
                continue
        if not is_jump(insn) or not operands:
            continue
        try:
            first = operands[0].type
            if first == capstone.x86.X86_OP_MEM:
                return True
            if first == capstone.x86.X86_OP_REG and indexed_memory:
                return True
        except Exception:
            continue
    return False


def reachable_addresses(blob, base):
    insns = list(detailed_disassembler().disasm(bytes(blob), int(base)))
    return _reachable_insn_addrs(insns, base, len(blob))


def peephole_stats():
    return dict.fromkeys(_PEEPHOLE_STAT_KEYS, 0)


def branch_stats():
    return dict.fromkeys(_BRANCH_STAT_KEYS, 0)


def peephole_function(blob, base, protected=None):
    insns = list(detailed_disassembler().disasm(bytes(blob), int(base)))
    out = bytearray(blob)
    reachable = _reachable_insn_addrs(insns, base, len(out))
    auto_targets = set()
    for _insn in insns:
        try:
            _target = immediate_target(_insn)
        except Exception:
            _target = None
        if _target is not None:
            try:
                auto_targets.add(int(_target))
            except (TypeError, ValueError):
                pass
        try:
            _rel = rip_relative(_insn)
        except Exception:
            _rel = None
        if _rel is not None:
            try:
                _disp_off, _disp_size, _disp = _rel
                auto_targets.add(
                    (int(_insn.address) + int(_insn.size) + int(_disp))
                    & 0xFFFFFFFFFFFFFFFF
                )
            except (TypeError, ValueError):
                pass
        try:
            auto_targets.update(int(_target) for _target in mem_refs(_insn))
        except Exception:
            pass
        try:
            auto_targets.update(int(_target) for _target in immediate_refs(_insn))
        except Exception:
            pass
    if protected:
        for _addr in protected:
            try:
                auto_targets.add(
                    int(_addr, 0) if isinstance(_addr, str) else int(_addr)
                )
            except (TypeError, ValueError):
                continue
    guarded = _interior_targets(insns, auto_targets)
    stats = peephole_stats()
    for insn in insns:
        addr = int(insn.address)
        off = addr - int(base)
        size = int(insn.size)
        if off < 0 or off + size > len(out):
            continue
        if addr not in reachable or addr in guarded:
            continue
        raw = bytes(out[off : off + size])
        mnemonic = str(insn.mnemonic or "").strip().lower()
        if mnemonic in ("mov", "xchg"):
            try:
                ops = list(insn.operands or ())
            except Exception:
                ops = []
            if len(ops) == 2:
                try:
                    both_reg = all(o.type == capstone.x86.X86_OP_REG for o in ops)
                except Exception:
                    both_reg = False
                if both_reg:
                    try:
                        n0 = str(insn.reg_name(ops[0].reg)).strip().lower()
                        n1 = str(insn.reg_name(ops[1].reg)).strip().lower()
                    except Exception:
                        n0 = n1 = None
                    if n0 is not None and n0 == n1:
                        try:
                            width = int(ops[0].size)
                        except Exception:
                            width = 0
                        if mnemonic == "mov":
                            should_nop = width == 8
                        else:
                            should_nop = width in (8, 2, 1)
                        if should_nop:
                            out[off : off + size] = optimal_nops(size)
                            stats["mov_self" if mnemonic == "mov" else "xchg_self"] += 1
                            continue
        if mnemonic == "lea":
            try:
                ops = list(insn.operands or ())
            except Exception:
                ops = []
            if len(ops) == 2:
                try:
                    dst_is_reg = ops[0].type == capstone.x86.X86_OP_REG
                    src_is_mem = ops[1].type == capstone.x86.X86_OP_MEM
                except Exception:
                    dst_is_reg = src_is_mem = False
                if dst_is_reg and src_is_mem:
                    try:
                        dst = str(insn.reg_name(ops[0].reg)).strip().lower()
                    except Exception:
                        dst = None
                    try:
                        mem = ops[1].mem
                        segment = int(mem.segment)
                    except Exception:
                        segment = 0
                    if segment:
                        continue
                    try:
                        mem = ops[1].mem
                        base_raw = (
                            str(insn.reg_name(mem.base)).strip().lower()
                            if mem.base
                            else None
                        )
                        index_raw = (
                            str(insn.reg_name(mem.index)).strip().lower()
                            if mem.index
                            else None
                        )
                        has_base = bool(mem.base)
                        has_index = bool(mem.index)
                        disp = int(mem.disp)
                        scale = int(mem.scale)
                    except Exception:
                        base_raw = index_raw = None
                        has_base = has_index = True
                        disp, scale = 1, 2
                    try:
                        width = int(ops[0].size)
                    except Exception:
                        width = 0
                    base_self = (
                        has_base
                        and not has_index
                        and dst is not None
                        and dst == base_raw
                        and disp == 0
                        and scale == 1
                    )
                    index_self = (
                        has_index
                        and not has_base
                        and dst is not None
                        and dst == index_raw
                        and disp == 0
                        and scale == 1
                    )
                    if width == 8 and (base_self or index_self):
                        out[off : off + size] = optimal_nops(size)
                        stats["lea_self"] += 1
                        continue
        if mnemonic in (
            "shl",
            "sal",
            "shr",
            "sar",
            "rol",
            "ror",
        ):
            try:
                ops = list(insn.operands or ())
            except Exception:
                ops = []
            if len(ops) == 2:
                try:
                    reg_dst = ops[0].type == capstone.x86.X86_OP_REG
                    imm_zero = (
                        ops[1].type == capstone.x86.X86_OP_IMM and int(ops[1].imm) == 0
                    )
                except Exception:
                    reg_dst = imm_zero = False
                if reg_dst and imm_zero:
                    try:
                        dst_width = int(ops[0].size)
                    except Exception:
                        dst_width = 0
                    if dst_width == 4:
                        pass
                    else:
                        out[off : off + size] = optimal_nops(size)
                        stats["shift_zero"] += 1
                        continue
        if (
            len(raw) == 10
            and raw[:1] in (b"\x48", b"\x49")
            and raw[1:2] in (bytes([0xB8 + r]) for r in range(8))
        ):
            try:
                imm_value = struct.unpack("<q", raw[2:])[0]
                imm_u = struct.unpack("<Q", raw[2:])[0]
            except Exception:
                imm_value = imm_u = None
            if imm_value is not None:
                reg_idx = raw[1] - 0xB8
                is_extended = raw[:1] == b"\x49"
                if is_extended:
                    reg32 = [
                        "r8d",
                        "r9d",
                        "r10d",
                        "r11d",
                        "r12d",
                        "r13d",
                        "r14d",
                        "r15d",
                    ][reg_idx]
                    reg64 = [
                        "r8",
                        "r9",
                        "r10",
                        "r11",
                        "r12",
                        "r13",
                        "r14",
                        "r15",
                    ][reg_idx]
                else:
                    reg32 = [
                        "eax",
                        "ecx",
                        "edx",
                        "ebx",
                        "esp",
                        "ebp",
                        "esi",
                        "edi",
                    ][reg_idx]
                    reg64 = [
                        "rax",
                        "rcx",
                        "rdx",
                        "rbx",
                        "rsp",
                        "rbp",
                        "rsi",
                        "rdi",
                    ][reg_idx]
                replacement = None
                if 0 <= imm_u <= 0xFFFFFFFF:
                    try:
                        enc = assemble(f"mov {reg32}, 0x{imm_u:x}", int(base) + off)
                        if len(enc) in (5, 6):
                            replacement = enc
                    except Exception:
                        replacement = None
                elif -(2**31) <= imm_value <= 2**31 - 1:
                    try:
                        enc = assemble(f"mov {reg64}, {imm_value}", int(base) + off)
                        if len(enc) == 7:
                            replacement = enc
                    except Exception:
                        replacement = None
                if replacement is not None and len(replacement) < size:
                    out[off : off + len(replacement)] = replacement
                    pad = size - len(replacement)
                    if pad:
                        out[off + len(replacement) : off + size] = optimal_nops(pad)
                    stats["movabs"] += 1
                    continue
        if mnemonic == "nop":
            optimal = optimal_nops(size)
            if bytes(raw) != optimal:
                out[off : off + size] = optimal
                stats["nop_norm"] += 1
                continue
    return bytes(out), stats


def branch_function(blob, base, protected=None):
    insns = list(detailed_disassembler().disasm(bytes(blob), int(base)))
    by_addr = {int(i.address): i for i in insns}
    order = sorted(by_addr)
    reachable = _reachable_insn_addrs(insns, base, len(blob))
    protected_targets = set()
    for addr in protected or ():
        try:
            protected_targets.add(int(addr, 0) if isinstance(addr, str) else int(addr))
        except (TypeError, ValueError):
            continue
    for insn in insns:
        target = immediate_target(insn)
        if target is not None:
            protected_targets.add(int(target))
        try:
            protected_targets.update(int(_target) for _target in mem_refs(insn))
        except Exception:
            pass
        try:
            protected_targets.update(int(_target) for _target in immediate_refs(insn))
        except Exception:
            pass
    if any(
        int(insn.address) in reachable
        and is_control_flow(insn)
        and immediate_target(insn) is None
        for insn in insns
    ):
        protected_targets.update(order)
    guarded = _interior_targets(insns, protected_targets)
    out = bytearray(blob)
    stats = branch_stats()
    jmp_targets = {}
    for insn in insns:
        addr = int(insn.address)
        if addr not in reachable or addr in guarded:
            continue
        if str(insn.mnemonic or "").strip().lower() != "jmp":
            continue
        target = immediate_target(insn)
        if target is not None:
            jmp_targets[addr] = target

    def _follow_chain(start):
        seen = set()
        current = start
        hops = 0
        while current in jmp_targets and hops < 16:
            if current in seen:
                return None
            seen.add(current)
            nxt_target = jmp_targets[current]
            if nxt_target == start:
                return None
            current = nxt_target
            hops += 1
            if current not in jmp_targets:
                return current
        return None

    removed = set()
    for insn in insns:
        addr = int(insn.address)
        off = addr - int(base)
        size = int(insn.size)
        if off < 0 or off + size > len(out):
            continue
        if off in removed:
            continue
        if addr not in reachable or addr in guarded:
            continue
        mnemonic = str(insn.mnemonic or "").strip().lower()
        if mnemonic != "jmp" and not (mnemonic.startswith("j") and mnemonic != "jmp"):
            continue
        target = immediate_target(insn)
        if target is None:
            continue
        fallthrough = addr + size
        if target == fallthrough:
            out[off : off + size] = optimal_nops(size)
            removed.add(off)
            if mnemonic == "jmp":
                stats["jmp_next"] += 1
            else:
                stats["jcc_next"] += 1
            continue
        if target in jmp_targets:
            final = _follow_chain(target)
            folded = False
            if final is not None and final != int(insn.address):
                if size in (2, 3):
                    new_disp = final - (int(insn.address) + size)
                    if -128 <= new_disp <= 127:
                        out[off + size - 1] = new_disp & 0xFF
                        folded = True
                elif size in (5, 6):
                    new_disp = final - (int(insn.address) + size)
                    if -(2**31) <= new_disp < 2**31:
                        try:
                            out[off + size - 4 : off + size] = struct.pack(
                                "<i", new_disp
                            )
                            folded = True
                        except struct.error:
                            folded = False
            if folded:
                if mnemonic == "jmp":
                    stats["jmp_fold"] += 1
                else:
                    stats["jcc_fold"] += 1
                continue
            if mnemonic == "jmp":
                continue
        elif mnemonic == "jmp":
            continue
        nxt = by_addr.get(fallthrough)
        if nxt is None or str(nxt.mnemonic or "").strip().lower() != "jmp":
            continue
        next_target = immediate_target(nxt)
        nxt_off = int(nxt.address) - int(base)
        nxt_size = int(nxt.size)
        if (
            next_target is None
            or nxt_off < 0
            or nxt_off + nxt_size > len(out)
            or nxt_off in removed
            or int(nxt.address) not in reachable
            or int(nxt.address) in guarded
        ):
            continue
        if (
            target != fallthrough + nxt_size
            or next_target == int(insn.address)
            or next_target == int(nxt.address)
        ):
            continue
        if int(nxt.address) in protected_targets:
            continue
        new_disp = next_target - fallthrough
        if _invert_jcc_in_place(out, off, size, new_disp):
            out[nxt_off : nxt_off + nxt_size] = optimal_nops(nxt_size)
            removed.add(nxt_off)
            jmp_targets.pop(int(nxt.address), None)
            stats["jcc_invert"] += 1
    return bytes(out), stats


def strip_trailing_nops(blob):
    insns = list(detailed_disassembler().disasm(bytes(blob), 0))
    if not insns:
        return bytes(blob), 0
    targets = set()
    for insn in insns:
        try:
            targets.update(int(target) for target in branch_imm_targets(insn))
        except Exception:
            pass
        try:
            targets.update(int(target) for target in mem_refs(insn))
        except Exception:
            pass
        try:
            targets.update(int(target) for target in immediate_refs(insn))
        except Exception:
            pass
    end = len(blob)
    for insn in reversed(insns):
        mnemonic = str(insn.mnemonic or "").strip().lower()
        raw = bytes(insn.bytes)
        is_pad = mnemonic == "nop" or raw == b"\xcc" * len(raw)
        if not is_pad:
            break
        end = int(insn.address)
    if any(end <= target < len(blob) for target in targets):
        return bytes(blob), 0
    return bytes(blob[:end]), len(blob) - end


def verify_text(new_text, base, old_to_new=None):
    base = int(base)
    limit = base + len(new_text)
    insns = list(detailed_disassembler().disasm(bytes(new_text), base))
    if not insns:
        raise ValueError("optimized .text disassembles to no instructions")
    addrs = {int(i.address) for i in insns}
    ends = {int(i.address) + int(i.size) for i in insns}
    if old_to_new:
        for (_old_lo, _old_hi), (new_lo, new_hi) in old_to_new.items():
            if new_lo not in addrs:
                raise ValueError(
                    f"optimized function at 0x{new_lo:x} is not an instruction boundary"
                )
            if (
                new_hi not in addrs
                and new_hi not in ends
                and new_hi != int(base) + len(new_text)
            ):
                raise ValueError(
                    f"optimized function at 0x{new_lo:x} does not end on an "
                    "instruction boundary"
                )
    for insn in insns:
        if int(insn.size) <= 0:
            raise ValueError(f"zero-size instruction at 0x{int(insn.address):x}")
    for insn in insns:
        if not is_control_flow(insn):
            continue
        target = immediate_target(insn)
        if target is None:
            continue
        if base <= target < limit and target not in addrs:
            raise ValueError(
                f"branch at 0x{int(insn.address):x} targets 0x{target:x}, which is "
                "not an instruction boundary"
            )
        size = int(insn.size)
        if size in (2, 3):
            disp = target - (int(insn.address) + size)
            if not -128 <= disp <= 127:
                raise ValueError(
                    f"short branch at 0x{int(insn.address):x} out of range"
                )
        elif size in (5, 6):
            disp = target - (int(insn.address) + size)
            if not -(2**31) <= disp < 2**31:
                raise ValueError(
                    f"branch at 0x{int(insn.address):x} out of range after layout"
                )
    for insn in insns:
        rel = rip_relative(insn)
        if rel is None:
            if has_rip_memory(insn):
                raise ValueError(
                    f"unsupported RIP-relative encoding at 0x{int(insn.address):x}"
                )
            continue
        _disp_off, disp_size, _cur_disp = rel
        if disp_size != 4:
            raise ValueError(
                f"unsupported RIP-relative encoding at 0x{int(insn.address):x}"
            )


def _is_duration_event(event):
    try:
        return str(event).split(":", 1)[0].strip() == "duration_time"
    except Exception:
        return False


def _opcode_body(raw):
    index = 0
    while index < len(raw) and raw[index] in _INSTRUCTION_PREFIXES:
        index += 1
    if index < len(raw) and 0x40 <= raw[index] <= 0x4F:
        index += 1
    return raw[index:]


@functools.cache
def _imm(value):
    return f"0x{value & 0xFFFFFFFFFFFFFFFF:x}"


def _interior_targets(insns, protected):
    values = set()
    for target in protected or ():
        try:
            values.add(int(target, 0) if isinstance(target, str) else int(target))
        except (TypeError, ValueError):
            continue
    targets = sorted(values)
    if not targets:
        return set()
    guarded = set()
    for insn in insns:
        try:
            addr = int(insn.address)
            end = addr + int(insn.size)
        except Exception:
            continue
        idx = bisect.bisect_right(targets, addr)
        if idx < len(targets) and targets[idx] < end:
            guarded.add(addr)
    return guarded


def _reachable_insn_addrs(insns, base, size):
    base = int(base)
    end = base + int(size)
    by_addr = {}
    for insn in insns:
        try:
            by_addr[int(insn.address)] = insn
        except Exception:
            continue
    reachable = set()
    work = [base]
    while work:
        addr = work.pop()
        insn = by_addr.get(addr)
        if insn is None or addr in reachable:
            continue
        reachable.add(addr)
        try:
            insn_size = int(insn.size)
            fallthrough = addr + insn_size
            mnemonic = str(insn.mnemonic or "").strip().lower()
        except Exception:
            continue
        target = immediate_target(insn)
        if is_jump(insn):
            if target is not None and base <= target < end and target in by_addr:
                work.append(int(target))
            if mnemonic not in ("jmp", "ljmp") and fallthrough in by_addr:
                work.append(fallthrough)
            continue
        if is_call(insn):
            if target is not None and base <= target < end and target in by_addr:
                work.append(int(target))
            if fallthrough in by_addr:
                work.append(fallthrough)
            continue
        if mnemonic in _TERMINATOR_MNEMONICS:
            continue
        if fallthrough in by_addr:
            work.append(fallthrough)
    return reachable


def _pte_protection(prot):
    return (int(prot) & _PROT_W, not int(prot) & _PROT_X)


@functools.cache
def _mprotect_asm(page, pages, prot, toggle, prologue):
    try:
        page = int(page) & ~(mmap.PAGESIZE - 1)
        pages = max(int(pages), 1)
    except (TypeError, ValueError):
        pages = 1
    if toggle:
        body = [
            f"mov rdi, {imm(page)}",
            f"mov rsi, {imm(pages * mmap.PAGESIZE)}",
            f"mov rdx, 0x{_PROT_RWX:x}",
        ]
        delta = _PROT_RWX ^ int(prot)
        if (
            not delta
            or delta & (delta - 1)
            or _pte_protection(_PROT_RWX) == _pte_protection(prot)
        ):
            raise ValueError(
                f"protection 0x{int(prot):x} cannot be alternated with "
                f"0x{_PROT_RWX:x}: an mprotect that leaves the pte unchanged is "
                f"a no-op in the kernel, so the translation is never dropped"
            )
        body += [
            "mov rax, r8",
            "and rax, 1",
            f"shl rax, {delta.bit_length() - 1}",
            "sub rdx, rax",
        ]
    else:
        body = [
            f"mov rdi, {imm(page)}",
            f"mov rsi, {imm(pages * mmap.PAGESIZE)}",
            f"mov rdx, 0x{int(prot):x}",
        ]
    body += [f"mov rax, {_NR_MPROTECT}", "syscall"]
    if not prologue:
        return "\n".join(body)
    return "\n".join((*_TLB_SAVE, *body, *_TLB_RESTORE))


def _merge_pages(pages, merge_gap, max_pages):
    runs = []
    for page in pages:
        count = (page - runs[-1][0]) // mmap.PAGESIZE + 1 if runs else 1
        if runs and count <= runs[-1][1] + merge_gap and count <= max_pages:
            runs[-1][1] = count
        else:
            runs.append([page, 1])
    return [tuple(run) for run in runs]


def _split_run(run, blocked):
    start, count = run
    stop = start + count * mmap.PAGESIZE
    out, low = [], start
    for page in blocked:
        if page < low or page >= stop:
            continue
        if page > low:
            out.append((low, (page - low) // mmap.PAGESIZE))
        low = page + mmap.PAGESIZE
    if low < stop:
        out.append((low, (stop - low) // mmap.PAGESIZE))
    return out


def _tlb_block(addresses, prot, invalidate, avoid=(), toggle=True):
    runs = page_runs(addresses, avoid=avoid)
    if not runs:
        return ""
    if invalidate:
        body = [tlb_inval_asm(page, count, prot, False, toggle) for page, count in runs]
    else:
        body = [tlb_restore_call(page, count, False) for page, count in runs]
    return "\n".join((*_TLB_SAVE, *body, *_TLB_RESTORE))


def _evict_groups(addresses, rate, mem_levels=None, tlb_levels=None):
    mem_levels = mem_levels or {}
    tlb_levels = tlb_levels or {}
    groups = {
        "L1d": [],
        "L1i": [],
        "L2": [],
        "L3": [],
        "TLBd": [],
        "TLBi": [],
        "DRAM": [],
    }
    rest = []
    for a in addresses:
        level_spec = mem_levels.get(a)
        level_spec = level_spec if isinstance(level_spec, dict) else {}
        for tier in _TLB_TIERS:
            value = level_spec.get(tier, tlb_levels.get(tier, None))
            try:
                value = int(value)
            except (TypeError, ValueError):
                continue
            if value < 100:
                groups[tier].append(a)
        data_spec = {k: v for k, v in level_spec.items() if k in _DATA_TIERS}
        if data_spec:
            groups[_cache_tier(data_spec)].append(a)
        elif level_spec.get("L1i") is not None:
            try:
                l1i = int(_tier_rate(level_spec, "L1i"))
            except (TypeError, ValueError):
                l1i = 0
            if l1i < 100:
                groups["L1i"].append(a)
        else:
            rest.append(a)
    remaining = len(rest)
    quotas = {"L1d": int(remaining * rate("L1d") / 100.0)}
    remaining -= quotas["L1d"]
    quotas["L2"] = int(remaining * rate("L2") / 100.0)
    remaining -= quotas["L2"]
    quotas["L3"] = int(remaining * rate("L3") / 100.0)
    remaining -= quotas["L3"]
    quotas["DRAM"] = remaining
    order = ("L1d", "L2", "L3", "DRAM")
    idx = 0
    for a in rest:
        for _ in range(len(order)):
            tier = order[idx % len(order)]
            idx += 1
            if quotas[tier] > 0:
                groups[tier].append(a)
                quotas[tier] -= 1
                break
    return groups


def _detour_prefix_lines(
    point_id, events, indices, buf_base, layout, save_flags=True, tid_off=None
):
    lines = [f"lea rsp, [rsp-{int(_RED_ZONE)}]"]
    if save_flags:
        lines += ["pushfq"]
    lines += _profile_record_lines(point_id, events, indices, buf_base, layout, tid_off)
    lines += ["pop r11", "pop rdx", "pop rcx", "pop rax"]
    if save_flags:
        lines += ["popfq"]
    lines += [f"lea rsp, [rsp+{int(_RED_ZONE)}]"]
    return lines


def _prefix_len(lines, tramp_addr):
    return len(assemble("\n".join(lines), int(tramp_addr)))


def _func_entry_prefix_lines(
    point_id, events, indices, buf_base, layout, shadow_top, exit_addr, tid_off=None
):
    lines = [f"lea rsp, [rsp-{int(_RED_ZONE)}]"]
    lines += _profile_record_lines(point_id, events, indices, buf_base, layout, tid_off)
    lines += ["pop r11", "pop rdx", "pop rcx", "pop rax"]
    if tid_off is None:
        ret_off = int(_RED_ZONE) + 24
        lines += [
            "push rax",
            "push rcx",
            "push r11",
            f"mov rax, [rsp+{ret_off}]",
            f"movabs rcx, 0x{int(shadow_top) & 0xFFFFFFFFFFFFFFFF:x}",
            "mov r11, [rcx]",
            "mov [r11], rax",
            "lea r11, [r11+8]",
            "mov [rcx], r11",
            f"movabs r11, 0x{int(exit_addr) & 0xFFFFFFFFFFFFFFFF:x}",
            f"mov [rsp+{ret_off}], r11",
            "pop r11",
            "pop rcx",
            "pop rax",
        ]
    else:
        try:
            toff = int(tid_off) & 0xFFFFFFFF
        except (TypeError, ValueError):
            toff = 0
        tops = int(shadow_top) & 0xFFFFFFFFFFFFFFFF
        ret_off = int(_RED_ZONE) + 32
        lines += [
            "push rax",
            "push rcx",
            "push rdx",
            "push r11",
            f"mov eax, dword ptr fs:[0x{toff:x}]",
            f"and eax, 0x{int(_SHADOW_MASK):x}",
            f"mov rdx, [rsp+{ret_off}]",
            f"movabs rcx, 0x{tops:x}",
            "mov r11, [rcx+rax*8]",
            "mov [r11], rdx",
            "lea r11, [r11+8]",
            "mov [rcx+rax*8], r11",
            f"movabs r11, 0x{int(exit_addr) & 0xFFFFFFFFFFFFFFFF:x}",
            f"mov [rsp+{ret_off}], r11",
            "pop r11",
            "pop rdx",
            "pop rcx",
            "pop rax",
        ]
    lines += [f"lea rsp, [rsp+{int(_RED_ZONE)}]"]
    return lines


def _tier_tag(key):
    try:
        s = str(key).strip()
    except Exception:
        return None
    return _tier_tag_cached(s)


def _config_tier(key, name):
    aliases = _CACHE_CONFIG_TIERS.get(key)
    if not aliases:
        return None
    try:
        s = str(name).strip()
    except Exception:
        return None
    low = s.lower()
    for alias, tier in aliases.items():
        if alias.lower() == low:
            return tier
    return None


def _config_tier_name(name, tiers):
    try:
        s = str(name).strip().lower()
    except Exception:
        return None
    if s == "l1":
        for tier in tiers:
            if tier in ("L1d", "L1i", "TLBd", "TLBi"):
                return tier
        return None
    if s in ("l2", "l3"):
        tier = s.upper()
        return tier if tier in tiers else None
    return None


def _cache_key_for_tiers(tiers):
    tiers = tuple(tiers)
    for key, key_tiers in _CACHE_TIERS_BY_KEY.items():
        if tiers == tuple(key_tiers):
            return key
    return None


@functools.cache
def _tier_tag_cached(s):
    hit = _CACHE_TIER_TAGS.get(s)
    if hit is not None:
        return hit
    low = s.lower()
    for k, v in _CACHE_TIER_TAGS.items():
        if k.lower() == low:
            return v
    return None


def _tier_family(tier):
    if tier in _DATA_TIERS or tier == "DRAM":
        return _DATA_TIERS
    return _CACHE_TIERS_BY_KEY_TIER.get(tier, (tier,))


def _rate(value):
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return max(0, min(100, int(value)))
    if isinstance(value, str):
        m = re.fullmatch(r"hit_rate\s*[:=]\s*(-?\d+)\s*", value.strip())
        if m:
            return max(0, min(100, int(m.group(1))))
    return None


def _shortcut_levels(tiers, name):
    if not isinstance(name, str):
        return None
    if tuple(tiers) == _DATA_TIERS:
        levels = _memory_shortcut(name)
        return dict(levels) if levels else None
    shortcut = _tier_shortcut(name)
    if not shortcut:
        return None
    return {tier: shortcut[tier] for tier in tiers}


def _tier_key_error(key, name, tiers):
    if _config_tier(key, name) is not None:
        return None
    tag = _tier_tag(name)
    if tag is None:
        return None
    names = _CACHE_CONFIG_LEVELS.get(key)
    if names:
        wanted = (
            f"{names[0]!r} or 'hit_rate' (the only level of {key})"
            if len(names) == 1
            else ", ".join(repr(n) for n in names)
        )
    elif len(tiers) == 1:
        wanted = f"'hit_rate' (the only tier of {key})"
    else:
        wanted = ", ".join(tiers)
    if tag in tiers:
        return ValueError(
            f"{tag!r} is an internal tier name; use {wanted} "
            f"(e.g. {{'{key}': {{'L1': {{'hit_rate': 50}}}}}}) "
            "or a shortcut like 'hot'/'cold'"
        )
    return ValueError(
        f"{tag!r} is not a {key} key; use {wanted} "
        f"(e.g. {{'{key}': {{'hit_rate': 50}}}}) or a shortcut like 'hot'/'cold'"
    )


def _tier_levels(config, key, tiers):
    level_spec = (config or {}).get(key)
    if level_spec is None:
        return None
    tier = tiers[0]
    if isinstance(level_spec, str):
        shortcut = _shortcut_levels(tiers, level_spec)
        if shortcut is None:
            raise ValueError(
                f"unknown cache shortcut {level_spec!r} for {key}; "
                "expected one of 'hot', 'warm', 'cool', 'cold'"
            )
        return shortcut
    if not isinstance(level_spec, dict):
        rate = _rate(level_spec)
        if rate is None:
            return None
        if len(tiers) == 1:
            return {tier: rate}
        return {t: rate if t == tier else 0 for t in tiers}
    if any(k in ("mem", "memory") for k in level_spec):
        bad = "memory" if "memory" in level_spec else "mem"
        raise ValueError(
            f"unknown cache key {bad!r}; use {key!r} directly "
            f"(e.g. {{{key!r}: {{'L1': {{'hit_rate': 100}}}}}})"
        )
    out = {t: None for t in tiers}
    for name, value in level_spec.items():
        error = _tier_key_error(key, name, tiers)
        if error is not None:
            raise error
        tag = _config_tier(key, name)
        if tag is not None:
            rate = _entry_rate(tag, value)
            if rate is not None:
                out[tag] = rate
            continue
        if str(name) == "hit_rate":
            rate = _rate(value)
            if rate is not None:
                out[tier] = rate
                for other in tiers[1:]:
                    if out[other] is None:
                        out[other] = 0
    if all(v is None for v in out.values()):
        return None
    return out


@functools.cache
def _tier_shortcut(name):
    if not isinstance(name, str):
        return None
    return _TIER_SHORTCUTS.get(name.strip().lower())


def _plain_rate(primary, tiers, rate):
    return {tier: rate if tier == primary else 0 for tier in tiers}


def _cache_tier(levels):
    best, best_rate = "DRAM", 0.0
    for tier in _DATA_TIERS:
        try:
            rate = _tier_rate(levels, tier)
        except AttributeError:
            rate = None
        if rate is None:
            continue
        try:
            rate = float(rate)
        except (TypeError, ValueError):
            continue
        if rate > best_rate:
            best, best_rate = tier, rate
    return best


def _first_val(val):
    if isinstance(val, (list, tuple)):
        return val[0] if val else 0
    return val


def _store_asm(addr, v):
    try:
        v = int(v, 0) if isinstance(v, str) else int(v)
    except (TypeError, ValueError):
        v = 0
    head = f"mov r12, {imm(addr)}"
    if 0 <= v < 256:
        return [head, f"mov byte ptr [r12], {imm(v)}"]
    if 0 <= v <= 0xFFFFFFFF:
        return [head, f"mov dword ptr [r12], {imm(v)}"]
    return [head, f"mov rax, {imm(v)}", "mov qword ptr [r12], rax"]


@functools.cache
def _is_addr_key(key):
    try:
        int(str(key), 0)
        return True
    except (TypeError, ValueError):
        return False


def _split_default_addrs(entry):
    if not isinstance(entry, dict):
        return entry, {}
    addrs = {}
    for key, level_spec in entry.items():
        if key == "default" or not _is_addr_key(key):
            continue
        addrs[int(str(key).strip(), 0)] = level_spec
    if not addrs:
        has_regs = any(
            k != "default" and not _is_addr_key(k) and _is_reg_key(k) for k in entry
        )
        if not has_regs:
            return entry, {}
        default = entry.get("default", entry)
        return default, {}
    default = entry.get("default", entry)
    return default, addrs


@functools.cache
def _is_reg_key(key):
    s = str(key).strip()
    if not s or s == "default":
        return False
    if _is_addr_key(s):
        return False
    if _tier_tag(s) is not None:
        return False
    if s.lower() in _CACHE_CONFIG_NAMES:
        return False
    if s.lower() in ("default", "hit_rate"):
        return False
    return True


def _split_default_regs(entry):
    if not isinstance(entry, dict):
        return {}
    return {
        canonical_data_reg(key): spec for key, spec in entry.items() if _is_reg_key(key)
    }


def _entry_rate(tier, level_spec):
    level_spec, _addrs = _split_default_addrs(level_spec)
    if level_spec is None:
        return None
    if isinstance(level_spec, str):
        s = level_spec.strip()
        if not s:
            return None
        rate = _rate(s)
        if rate is not None:
            return rate
        levels = _shortcut_levels(_tier_family(tier), s)
        return levels.get(tier) if levels is not None else None
    if isinstance(level_spec, (int, float)) and not isinstance(level_spec, bool):
        return max(0, min(100, int(level_spec)))
    if not isinstance(level_spec, dict):
        return None
    src = level_spec.get("hit_rate")
    rate = _rate(src)
    if rate is not None:
        return rate
    flat = src if isinstance(src, dict) else level_spec
    if not isinstance(flat, dict):
        return None
    parsed = normalize_cache_spec(flat, _tier_family(tier))
    return parsed.get(tier) if parsed else None


def _tier_rate(levels, tier):
    return levels.get(tier) if isinstance(levels, dict) else None


@functools.cache
def _memory_shortcut(name):
    if not isinstance(name, str):
        return None
    return _MEMORY_SHORTCUTS.get(name.strip().lower())


def _collect_cache_dicts(config, keys=("dcache", "icache", "dtlb", "itlb")):
    out = []
    if not isinstance(config, dict):
        return out
    for key in keys:
        value = config.get(key)
        if isinstance(value, dict):
            out.append(value)
    return out


def _merge_mem_cache(out, addr, levels):
    if not levels:
        return
    cur = out.get(addr)
    if cur is None:
        out[addr] = dict(levels)
        return
    for tier, rate in levels.items():
        cur[tier] = rate


def _value_write_loop(meta, data_ptr):
    cols = meta["K"]
    base = data_ptr or 0
    addrs = meta.get("write_addrs", meta["mem_addrs"])
    n = len(addrs)
    if n <= 0:
        return ""
    table_col = meta.get("write_table_col")
    if table_col is None:
        table_col = meta["evict_table_col"]
    t_addr = base + table_col * cols * 8
    t_vb = t_addr + n * 8
    return f"""\
    push r12
    push r13
    push r14
    push r15
    pushfq
    xor r15, r15
.perfwrite:
    movabs r14, {imm(t_addr)}
    mov r12, [r14 + r15*8]
    movabs r14, {imm(t_vb)}
    mov r14, [r14 + r15*8]
    mov r13, [r14 + r8*8]
    mov [r12], r13
.perfwritedone:
    inc r15
    cmp r15, {imm(n)}
    jne .perfwrite
    popfq
    pop r15
    pop r14
    pop r13
    pop r12
"""


def restore_values_asm(meta, data_ptr, addrs=None):
    if not meta or not addrs:
        return ""
    try:
        cols = int(meta["K"])
    except (KeyError, TypeError, ValueError):
        return ""
    base = int(data_ptr or 0)
    val_col = meta.get("val_col") or {}
    lines = []
    for addr in addrs:
        try:
            a = int(addr)
        except (TypeError, ValueError):
            continue
        row = val_col.get(a)
        if row is None:
            continue
        values = base + int(row) * cols * 8
        lines.extend(
            (
                f"movabs r11, {imm(values)}",
                "mov rax, [r11 + r8*8]",
                f"movabs r11, {imm(a)}",
                "mov [r11], rax",
            )
        )
    return "\n".join(lines)


def _canonical_reg(name):
    n = str(name).strip().lower()
    return _SUBREG_TO_FULL.get(n, n)


_REGISTERS_BY_NUMBER = {
    0: "rax",
    1: "rdx",
    2: "rcx",
    3: "rbx",
    4: "rsi",
    5: "rdi",
    6: "rbp",
    7: "rsp",
    8: "r8",
    9: "r9",
    10: "r10",
    11: "r11",
    12: "r12",
    13: "r13",
    14: "r14",
    15: "r15",
    16: "rip",
}


def canonical_register(name):
    return _canonical_reg(name)


def register_name(number):
    try:
        return _REGISTERS_BY_NUMBER.get(int(number))
    except (TypeError, ValueError):
        return None


def instruction_operands(insn):
    out = []
    try:
        operands = insn.operands
    except Exception:
        return ()
    for operand in operands or ():
        try:
            kind = operand.type
            if kind == capstone.x86.X86_OP_REG:
                out.append(("reg", _canonical_reg(insn.reg_name(operand.reg))))
            elif kind == capstone.x86.X86_OP_MEM:
                memory = operand.mem
                base = _canonical_reg(insn.reg_name(memory.base)) if memory.base else ""
                index = (
                    _canonical_reg(insn.reg_name(memory.index)) if memory.index else ""
                )
                try:
                    segment = int(memory.segment or 0)
                except (TypeError, ValueError):
                    segment = 0
                out.append(
                    (
                        "mem",
                        base,
                        index,
                        int(memory.disp),
                        int(operand.size or 0),
                        memory.base == capstone.x86.X86_REG_RIP,
                        segment,
                    )
                )
            elif kind == capstone.x86.X86_OP_IMM:
                out.append(("imm", int(operand.imm)))
            else:
                out.append(("other",))
        except Exception:  # pragma: no cover - defensive
            out.append(("other",))
    return tuple(out)


def destination_register(insn):
    operands = instruction_operands(insn)
    if operands and operands[0][0] == "reg":
        return operands[0][1]
    return None


def move_source(insn):
    mnemonic = str(getattr(insn, "mnemonic", "") or "").strip().lower()
    if not mnemonic.startswith("mov"):
        return None
    operands = instruction_operands(insn)
    return operands[1] if len(operands) > 1 else None


def is_flow(insn):
    mnemonic = _mnemonic(getattr(insn, "mnemonic", ""))
    return (
        is_branch_mnemonic(mnemonic)
        or is_return_mnemonic(mnemonic)
        or mnemonic in ("syscall", "sysret", "sysretq", "hlt", "ud2", "int3")
    )


def _is_pow2(n):
    try:
        n = int(n)
    except (TypeError, ValueError):
        return False
    return n > 0 and (n & (n - 1)) == 0


def _scale_slot_lines(stride):
    stride = int(stride)
    if stride == 1:
        return []
    if _is_pow2(stride):
        return [f"shl rcx, {stride.bit_length() - 1}"]
    if stride % 8 == 0:
        c = stride // 8
        lea = {3: "lea rcx, [rcx+rcx*2]", 5: "lea rcx, [rcx+rcx*4]"}
        if c in lea:
            return [lea[c], "shl rcx, 3"]
        if c == 9:
            return ["lea rcx, [rcx+rcx*8]", "shl rcx, 3"]
    return [f"imul rcx, rcx, {stride}"]


def _profile_record_lines(point_id, events, indices, buf_base, layout, tid_off=None):
    events = list(events or [])
    if isinstance(indices, int) or indices is None:
        indices = [indices] * len(events)
    else:
        indices = list(indices)
    if len(indices) < len(events):
        raise ValueError(
            f"{len(events)} event(s) need {len(events)} rdpmc counter index/indices; "
            f"got {len(indices)}"
        )
    layout = dict(layout or profile_ring_layout(len(events)))
    cap_mask, stride, data_off, head_off = (
        layout["mask"],
        layout["stride"],
        layout["data_off"],
        layout["head_off"],
    )
    mid = int(point_id) & 0xFFFFFFFF
    lines = [
        "push rax",
        "push rcx",
        "push rdx",
        "push r11",
        f"mov r11, 0x{int(buf_base) & 0xFFFFFFFFFFFFFFFF:x}",
        "mov rax, 1",
        f"lock xadd qword ptr [r11 + {int(head_off)}], rax",
        "push rax",
        "mov rcx, rax",
        f"and rcx, 0x{int(cap_mask) & 0xFFFFFFFFFFFFFFFF:x}",
    ]
    lines += _scale_slot_lines(stride)
    lines += [
        f"lea r11, [r11 + rcx + {int(data_off)}]",
        f"mov dword ptr [r11], 0x{mid:x}",
    ]
    if tid_off is not None:
        lines += [
            f"mov eax, dword ptr fs:[0x{int(tid_off) & 0xFFFFFFFF:x}]",
            f"mov [r11+{_TRACK_SLOT_TID_OFF}], eax",
        ]
    for i, ev in enumerate(events):
        off = _TRACK_SLOT_EVENTS_OFF + 8 * i
        lines.append("lfence")
        if _is_duration_event(ev):
            lines.append("rdtsc")
        else:
            idx = indices[i] if i < len(indices) else None
            if idx is None:
                raise ValueError(f"event {ev!r} requires an rdpmc counter index")
            lines.append(f"mov ecx, 0x{int(idx) & 0xFFFFFFFF:x}")
            lines.append("rdpmc")
        lines.append("shl rdx, 32")
        lines.append("or rax, rdx")
        lines.append(f"mov [r11+{off}], rax")
    lines += [
        "pop rax",
        "mov qword ptr [r11+8], rax",
    ]
    return lines


def _assemble_jmp(from_addr, to_addr):
    return bytes(
        assemble(f"jmp 0x{int(to_addr) & 0xFFFFFFFFFFFFFFFF:x}", int(from_addr))
    )


class _Undetourable(ValueError):
    pass


def _expand_short_branch(insn_bytes, new_rel):
    if len(insn_bytes) < 1:
        raise _Undetourable("empty branch insn")
    op0 = insn_bytes[0]
    if op0 == 0xEB:
        return b"\xe9" + struct.pack("<i", new_rel)
    if 0x70 <= op0 <= 0x7F:
        return b"\x0f" + bytes([0x80 + (op0 - 0x70)]) + struct.pack("<i", new_rel)
    raise _Undetourable(
        f"short branch opcode 0x{op0:02x} has no rel32 form "
        "(loop/jcxz cannot be relocated far)"
    )


def _invert_jcc_in_place(out, off, size, displacement):
    off = int(off)
    size = int(size)
    if off < 0 or size <= 0 or off + size > len(out):
        return False
    raw = bytes(out[off : off + size])
    if size == 2 and len(raw) == 2 and 0x70 <= raw[0] <= 0x7F:
        if not -128 <= displacement <= 127:
            return False
        out[off] = raw[0] ^ 1
        out[off + 1] = displacement & 0xFF
        return True
    if size == 6 and len(raw) == 6 and raw[0] == 0x0F and 0x80 <= raw[1] <= 0x8F:
        if not -(2**31) <= displacement < 2**31:
            return False
        out[off + 1] = raw[1] ^ 1
        struct.pack_into("<i", out, off + 2, displacement)
        return True
    return False
