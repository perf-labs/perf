# Dependency chains: serial versus paired accumulators with identical results.
# REQUIRES: x86_64
# RUN: perf benchmark %s:reduce_chain..reduce_chain_end -n chain -e duration_time --data.arg0=1000 --json %t.chain.json -m throughput --branch=predictable --dcache=hot --dtlb=hot --icache=hot --itlb=hot --code.align=16 --func.align=16 --func.order=native
# RUN: perf benchmark %s:reduce_pairs..reduce_pairs_end -n pairs -e duration_time --data.arg0=1000 --json %t.pairs.json -m throughput --branch=predictable --dcache=hot --dtlb=hot --icache=hot --itlb=hot --code.align=16 --func.align=16 --func.order=native
# RUN: perf compare --baseline chain -e duration_time/operations -- %t.chain.json %t.pairs.json
# RUN: perf analyze %s:reduce_chain..reduce_chain_end -e index,assembly-intel,latency,throughput --data.arg0=64
# TIP: pin -m throughput for the loop or --branch=predictable for the loop condition; add -e cycles,instructions,@ipc

.intel_syntax noprefix
.text
.globl reduce_chain
.type reduce_chain, @function
reduce_chain:
    xor eax, eax
    xor ecx, ecx
    jmp .Lchain_check
.Lchain_loop:
    mov rdx, rcx
    lea r8, [rcx + 3]
    imul rdx, r8
    inc rdx
    add rax, rdx
    inc rcx
.Lchain_check:
    cmp rcx, rdi
    jl .Lchain_loop
    ret
reduce_chain_end:

.globl reduce_pairs
.type reduce_pairs, @function
reduce_pairs:
    xor eax, eax
    xor r9d, r9d
    xor ecx, ecx
.Lpairs_loop:
    lea rdx, [rcx + 1]
    cmp rdx, rdi
    jge .Lpairs_tail
    mov r8, rcx
    lea r10, [rcx + 3]
    imul r8, r10
    inc r8
    add rax, r8
    mov r8, rdx
    lea r10, [rdx + 3]
    imul r8, r10
    inc r8
    add r9, r8
    add rcx, 2
    jmp .Lpairs_loop
.Lpairs_tail:
    cmp rcx, rdi
    jge .Lpairs_done
    mov r8, rcx
    lea r10, [rcx + 3]
    imul r8, r10
    inc r8
    add rax, r8
.Lpairs_done:
    add rax, r9
    ret
reduce_pairs_end:
.section .note.GNU-stack,"",@progbits
