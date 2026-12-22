# REQUIRES: x86_64, pmu
# RUN: perf benchmark spec.s:nop -m latency -e @core
# RUN: perf benchmark spec.s:add -m latency -e cycles
# RUN: perf benchmark spec.s:imul -m latency -e cycles
# RUN: perf benchmark spec.s:div32 -m latency -e cycles
# RUN: perf benchmark spec.s:div64 -m latency -e cycles
# RUN: perf benchmark spec.s:addss -m latency -e cycles
# RUN: perf benchmark spec.s:mulss -m latency -e cycles
# RUN: perf benchmark spec.s:divss -m latency -e cycles
# RUN: perf benchmark spec.s:divsd -m latency -e cycles
# RUN: perf benchmark spec.s:sqrtss -m latency -e cycles
# RUN: perf benchmark spec.s:sqrtsd -m latency -e cycles
# RUN: perf benchmark spec.s:paddd -m latency -e cycles
# RUN: perf benchmark spec.s:vpaddd -m latency -e cycles
# RUN: perf benchmark spec.s:mulpd -m latency -e cycles
# RUN: perf benchmark spec.s:load -m latency -e cycles
# RUN: perf benchmark spec.s:store -m latency -e cycles
# RUN: perf benchmark spec.s:branch..branch_end -m latency -e cycles
# RUN: perf benchmark spec.s:rdtsc -m latency -e cycles
# RUN: perf benchmark spec.s:imul -m latency -e cycles --code.align=1,16,64 | perf view -e cycles/operations -g config.code.align --stat median
# RUN: perf analyze spec.s:load -e index,assembly-intel,latency,throughput
# RUN: perf analyze spec.s:imul -e index,assembly-intel,latency,throughput
# RUN: perf analyze spec.s:div32 -e index,assembly-intel,latency,throughput
# RUN: perf analyze spec.s:div64 -e index,assembly-intel,latency,throughput
# RUN: perf analyze spec.s:addss -e index,assembly-intel,latency,throughput
# RUN: perf analyze spec.s:mulss -e index,assembly-intel,latency,throughput
# RUN: perf analyze spec.s:divss -e index,assembly-intel,latency,throughput
# RUN: perf analyze spec.s:divsd -e index,assembly-intel,latency,throughput
# RUN: perf analyze spec.s:sqrtss -e index,assembly-intel,latency,throughput
# RUN: perf analyze spec.s:sqrtsd -e index,assembly-intel,latency,throughput
# RUN: perf analyze spec.s:paddd -e index,assembly-intel,latency,throughput
# RUN: perf analyze spec.s:vpaddd -e index,assembly-intel,latency,throughput
# RUN: perf analyze spec.s:mulpd -e index,assembly-intel,latency,throughput
# RUN: perf analyze spec.s:branch..branch_end -e index,assembly-intel,latency,throughput
# RUN: perf analyze spec.s:rdtsc -e index,assembly-intel,latency,throughput
# TIP: pin --branch=predictable --dcache=hot for faster runs; compare measured cycles with analyze's documented latency/throughput (uops.info); try -m throughput or -e cycles,@ipc; pipe a sweep and analyze output to perf view or perf plot; the model is per instruction, the benchmark is your host

.intel_syntax noprefix
.text

.globl nop
nop:
    nop
    ret

.globl rdtsc
rdtsc:
    rdtsc
    ret

.globl add
add:
    add rax, rdi
    ret

.globl imul
imul:
    imul rax, rdi
    ret

.globl div32
div32:
    mov eax, 100
    xor edx, edx
    mov ecx, 3
    div ecx
    ret

.globl div64
div64:
    mov eax, 100
    xor edx, edx
    mov ecx, 3
    div rcx
    ret

.globl addss
addss:
    addss xmm0, xmm0
    ret

.globl mulss
mulss:
    mulss xmm0, xmm0
    ret

.globl divss
divss:
    divss xmm0, xmm0
    ret

.globl divsd
divsd:
    divsd xmm0, xmm0
    ret

.globl sqrtss
sqrtss:
    sqrtss xmm0, xmm0
    ret

.globl sqrtsd
sqrtsd:
    sqrtsd xmm0, xmm0
    ret

.globl paddd
paddd:
    paddd xmm0, xmm0
    ret

.globl vpaddd
vpaddd:
    vpaddd ymm0, ymm0, ymm0
    ret

.globl mulpd
mulpd:
    mulpd xmm0, xmm1
    ret

.globl load
load:
    mov rax, [rdi]
    ret

.globl store
store:
    mov [rdi], rsi
    ret

.globl branch
branch:
    jmp .Lbranch_target
.Lbranch_target:
    nop
branch_end:
    ret

.section .note.GNU-stack,"",@progbits
