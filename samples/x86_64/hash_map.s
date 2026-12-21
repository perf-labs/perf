# Open-addressing hash map probe over a caller-provided table.
# REQUIRES: x86_64
# RUN: perf benchmark %s:flat_map_find..flat_map_find_end --data.arg0=0x4200000000 --data.arg1=42 '--data[0x4200000150]=42' -m throughput --dcache=hot,warm,cool,cold --branch=predictable,unpredictable --dtlb=hot --icache=hot --itlb=hot --code.align=16 --func.align=16 --func.order=native
# TIP: pin --dcache=hot for table probes, --branch=predictable for probe branches, or -m throughput; add -e cycles

.intel_syntax noprefix
.text
.globl flat_map_find
.type flat_map_find, @function
flat_map_find:
    mov rdx, rsi
    and edx, 1023
.Lmap_loop:
    mov rax, qword ptr [rdi + rdx * 8]
    test rax, rax
    je .Lmap_miss
    cmp rax, rsi
    je .Lmap_hit
    inc edx
    and edx, 1023
    jmp .Lmap_loop
.Lmap_hit:
    mov rax, rsi
    imul rax, rax, 7
    jmp .Lmap_done
.Lmap_miss:
    mov rax, -1
.Lmap_done:
    nop
    ret
flat_map_find_end:
.section .note.GNU-stack,"",@progbits
