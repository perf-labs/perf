# Branch prediction: conditional versus branchless selection.
# REQUIRES: x86_64
# RUN: perf benchmark %s:branchy..branchy_end -e duration_time --data.arg0='[0,1]' --json %t.branchy.json -m throughput --branch=predictable,unpredictable --dcache=hot --dtlb=hot --icache=hot --itlb=hot --code.align=16 --func.align=16 --func.order=native
# RUN: perf view -e duration_time/operations -g config.branch --stat min,median -- %t.branchy.json
# RUN: perf benchmark %s:branchless..branchless_end -e duration_time --data.arg0='[0,1]' --json %t.branchless.json -m throughput --dcache=hot --dtlb=hot --icache=hot --itlb=hot --code.align=16 --func.align=16 --func.order=native
# RUN: perf compare --baseline branchy..branchy_end -g mode -e duration_time/operations -- %t.branchy.json %t.branchless.json
# RUN: perf analyze %s:branchy..branchy_end -e index,assembly-intel,latency,throughput --data.arg0=1
# TIP: pin --branch=predictable (or unpredictable) for the condition or -m throughput; add -e cycles,branch-misses

.intel_syntax noprefix
.text
.globl branchy
.type branchy, @function
branchy:
    test dil, 1
    jne .Lbranch_odd
    lea rax, [rdi + rdi]
    add rax, 5
    jmp .Lbranch_done
.Lbranch_odd:
    lea rax, [rdi + rdi * 2]
    add rax, 1
.Lbranch_done:
    nop
    ret
branchy_end:

.globl branchless
.type branchless, @function
branchless:
    mov rcx, rdi
    and ecx, 1
    mov r8, rcx
    neg r8
    lea rax, [rdi + rdi * 2]
    add rax, 1
    lea rdx, [rdi + rdi]
    add rdx, 5
    and rax, r8
    not r8
    and rdx, r8
    or rax, rdx
    ret
branchless_end:
.section .note.GNU-stack,"",@progbits
