# Numeric loop kernels.
# REQUIRES: x86_64
# RUN: perf benchmark %s:sum_squares..sum_squares_end --data.arg0=1000 -m throughput --branch=predictable --dcache=hot --dtlb=hot --icache=hot --itlb=hot --code.align=16 --func.align=16 --func.order=native
# TIP: pin -m throughput for loops or --dcache=hot for the dot product; add -e cycles

.intel_syntax noprefix
.text
.globl sum_squares
.type sum_squares, @function
sum_squares:
    xor eax, eax
    xor ecx, ecx
    jmp .Lsum_check
.Lsum_loop:
    mov rdx, rcx
    imul rdx, rdx
    add rax, rdx
    inc rcx
.Lsum_check:
    cmp rcx, rdi
    jl .Lsum_loop
    ret
sum_squares_end:

.globl fib_iter
.type fib_iter, @function
fib_iter:
    xor eax, eax
    mov edx, 1
    xor ecx, ecx
    jmp .Lfib_check
.Lfib_loop:
    lea r8, [rax + rdx]
    mov rax, rdx
    mov rdx, r8
    inc rcx
.Lfib_check:
    cmp rcx, rdi
    jl .Lfib_loop
    ret
fib_iter_end:

.globl dot_product
.type dot_product, @function
dot_product:
    pxor xmm0, xmm0
    xor ecx, ecx
    jmp .Ldot_check
.Ldot_loop:
    movsd xmm1, qword ptr [rdi + rcx * 8]
    mulsd xmm1, qword ptr [rsi + rcx * 8]
    addsd xmm0, xmm1
    inc rcx
.Ldot_check:
    cmp rcx, rdx
    jl .Ldot_loop
    ret
dot_product_end:
.section .note.GNU-stack,"",@progbits
