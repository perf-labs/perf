# Call tracing: analyze follows direct calls and joins depth and models.
# REQUIRES: x86_64
# RUN: perf analyze %s:trace_caller..trace_end -e index,assembly-intel,depth,latency,throughput
# RUN: perf analyze %s:trace_caller..trace_end --mode=trace -e index,assembly-intel,depth,latency,throughput --data.arg0=3
# TIP: pin --mode=disassemble or trace; add --data.arg0=3 or --filter 'depth > 0'

.intel_syntax noprefix
.text
.globl trace_caller
.type trace_caller, @function
trace_caller:
    call trace_leaf
    lea esi, [rdi + 1]
    push rax
    mov edi, esi
    call trace_leaf
    pop rdx
    add eax, edx
    ret
trace_leaf:
    lea eax, [rdi + rdi * 2]
    inc eax
    ret
trace_end:
.section .note.GNU-stack,"",@progbits
