# Counter methods: pure and stateful variants.
# REQUIRES: x86_64
# RUN: perf benchmark %s:counter_mix..counter_mix_end -m throughput --branch=predictable --dcache=hot --dtlb=hot --icache=hot --itlb=hot --code.align=16 --func.align=16 --func.order=native
# RUN: perf benchmark %s:counter_accumulate..counter_accumulate_end --data.arg0=0x4200000000 --data.arg1=1000 '--data[0x4200000000:]=1' '--data[0x4200000008:]=3' -m throughput --dcache=hot,warm,cool,cold --branch=predictable --dtlb=hot --icache=hot --itlb=hot --code.align=16 --func.align=16 --func.order=native
# TIP: pin -m throughput for the loop, --branch=predictable for the condition, or --dcache=hot for the state; add -e cycles

.intel_syntax noprefix
.text
.globl counter_mix
.type counter_mix, @function
counter_mix:
    mov rax, rdi
    mov ecx, 8
    movabs r8, 6364136223846793005
    movabs r9, 1442695040888963407
.Lmix_loop:
    imul rax, r8
    add rax, r9
    mov rdx, rax
    sar rdx, 33
    xor rax, rdx
    dec ecx
    jne .Lmix_loop
    ret
counter_mix_end:

.globl counter_accumulate
.type counter_accumulate, @function
counter_accumulate:
    mov rax, qword ptr [rdi]
    xor ecx, ecx
    jmp .Lacc_check
.Lacc_loop:
    add rax, qword ptr [rdi]
    mov rdx, qword ptr [rdi + 8]
    add qword ptr [rdi], rdx
    inc rcx
.Lacc_check:
    cmp rcx, rsi
    jl .Lacc_loop
    ret
counter_accumulate_end:
.section .note.GNU-stack,"",@progbits
