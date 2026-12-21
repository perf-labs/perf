# Structured records: DWARF fields, source mapping, and control-flow graphs.
# REQUIRES: x86_64
# RUN: perf analyze %s:record_score..record_score_end -e index,depth,assembly-intel,latency,throughput --data.arg0=0x4200000000 '--data[0x4200000000]=7' '--data[0x4200000008]=3' '--data[0x4200000010]=5' '--data[0x4200000018]=2'
# RUN: perf analyze %s:record_score..record_score_end -e address,size,assembly-intel --data.arg0=0x4200000000 '--data[0x4200000000]=7' '--data[0x4200000008]=3' '--data[0x4200000010]=5' '--data[0x4200000018]=2' | perf plot --backend=ascii --figure.figsize='[10,6]' -t cfg
# TIP: pin --mode=disassemble or trace; add -e assembly-att or --arch=SKX

.intel_syntax noprefix
.text
.globl record_score
.type record_score, @function
record_score:
    mov rcx, qword ptr [rdi + 8]
    test rcx, rcx
    jle .Lweight_only
    mov rax, qword ptr [rdi + 0x18]
    imul rax, qword ptr [rdi + 0x10]
    imul rcx, qword ptr [rdi]
    add rax, rcx
    jmp .Lrecord_done
.Lweight_only:
    mov rax, qword ptr [rdi + 0x10]
.Lrecord_done:
    nop
    ret
record_score_end:
.section .note.GNU-stack,"",@progbits
