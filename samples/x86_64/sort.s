# Heap-backed sorting: pointer-and-length input, data scaling, and in-place writes.
# REQUIRES: x86_64
# RUN: perf benchmark %s:sort_bench..sort_bench_end -m throughput -e duration_time --data.arg1=16 --branch=predictable --dcache=hot --dtlb=hot --icache=hot --itlb=hot --code.align=16 --func.align=16 --func.order=native --json %t.sort.json
# RUN: perf view -e duration_time/operations --stat min,median -- %t.sort.json
# RUN: perf benchmark %s:sort_bench..sort_bench_end -m throughput -e duration_time --data.arg1='[8,16,32]' --branch=predictable --dcache=hot --dtlb=hot --icache=hot --itlb=hot --code.align=16 --func.align=16 --func.order=native --json %t.scale.json
# RUN: perf view -e duration_time/operations -g data.rsi --stat min,median -- %t.scale.json
# TIP: pin -m throughput, --branch=predictable, or --dcache=hot; vary --data.arg1='[8,16,32,64]'

.intel_syntax noprefix
.text
.globl sort_bench
.type sort_bench, @function
sort_bench:
    mov rcx, 1
    jmp .Lsort_outer_check
.Lsort_outer_loop:
    mov r8, qword ptr [rdi + rcx * 8]
    mov r9, rcx
.Lsort_inner_check:
    test r9, r9
    jle .Lsort_insert
    mov r10, qword ptr [rdi + r9 * 8 - 8]
    cmp r10, r8
    jbe .Lsort_insert
    mov qword ptr [rdi + r9 * 8], r10
    dec r9
    jmp .Lsort_inner_check
.Lsort_insert:
    mov qword ptr [rdi + r9 * 8], r8
    inc rcx
.Lsort_outer_check:
    cmp rcx, rsi
    jl .Lsort_outer_loop
    xor eax, eax
    cmp rsi, 0
    jle .Lsort_done
    mov rax, qword ptr [rdi]
.Lsort_done:
    nop
    ret
sort_bench_end:
.section .note.GNU-stack,"",@progbits
