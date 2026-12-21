# Memory hierarchy: contiguous versus strided traversal of heap-backed input.
# REQUIRES: x86_64
# RUN: perf benchmark %s:sum_strided..sum_strided_end -e duration_time --data.arg1=64 --data.arg2=512 --json %t.cache.json -m latency --dcache=hot,warm,cool,cold --branch=predictable --dtlb=hot --icache=hot --itlb=hot --code.align=16 --func.align=16 --func.order=native
# RUN: perf view -e duration_time/operations -g config.dcache --stat min,median -- %t.cache.json
# RUN: perf plot --backend=ascii --figure.figsize='[5,3]' -e duration_time/operations -g config.dcache -t bar -- %t.cache.json
# RUN: perf benchmark %s:sum_contiguous..sum_contiguous_end -e duration_time --data.arg1=64 --json %t.contiguous.json -m throughput --dcache=hot --branch=predictable --dtlb=hot --icache=hot --itlb=hot --code.align=16 --func.align=16 --func.order=native
# TIP: pin --dcache=hot or --dtlb=hot for memory accesses; use -m latency or -m throughput; try --heap.mode=zero

.intel_syntax noprefix
.text
.globl sum_contiguous
.type sum_contiguous, @function
sum_contiguous:
    xor eax, eax
    xor ecx, ecx
    jmp .Lcontiguous_check
.Lcontiguous_loop:
    add rax, qword ptr [rdi + rcx * 8]
    inc rcx
.Lcontiguous_check:
    cmp rcx, rsi
    jl .Lcontiguous_loop
    ret
sum_contiguous_end:

.globl sum_strided
.type sum_strided, @function
sum_strided:
    xor eax, eax
    xor ecx, ecx
    jmp .Lstrided_check
.Lstrided_loop:
    mov r8, rcx
    imul r8, rdx
    add rax, qword ptr [rdi + r8]
    inc rcx
.Lstrided_check:
    cmp rcx, rsi
    jl .Lstrided_loop
    ret
sum_strided_end:
.section .note.GNU-stack,"",@progbits
