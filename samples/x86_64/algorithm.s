# String algorithms: hash, scan, and in-place reversal.
# REQUIRES: x86_64
# RUN: perf benchmark %s:string_hash..string_hash_end --data.arg0=0x4200000000 --data.arg1=44 '--data[0x4200000000:]=the quick brown fox jumps over the lazy dog' -m throughput --dcache=hot,warm,cool,cold --branch=predictable,unpredictable --dtlb=hot --icache=hot --itlb=hot --code.align=16 --func.align=16 --func.order=native
# RUN: perf benchmark %s:count_vowels..count_vowels_end --data.arg0=0x4200000000 --data.arg1=44 '--data[0x4200000000:]=the quick brown fox jumps over the lazy dog' -m throughput --dcache=hot,warm,cool,cold --branch=predictable,unpredictable --dtlb=hot --icache=hot --itlb=hot --code.align=16 --func.align=16 --func.order=native
# RUN: perf benchmark %s:reverse_chars..reverse_chars_end --data.arg0=0x4200000000 --data.arg1=20 '--data[0x4200000000:]=abcdefghijklmnopqrst' -m throughput --dcache=hot,warm,cool,cold --branch=predictable,unpredictable --dtlb=hot --icache=hot --itlb=hot --code.align=16 --func.align=16 --func.order=native
# TIP: pin --dcache=hot for byte accesses or --branch=predictable for loops; add -e cycles

.intel_syntax noprefix
.text
.globl string_hash
.type string_hash, @function
string_hash:
    movabs rax, 1469598103934665603
    movabs r8, 1099511628211
    xor ecx, ecx
    jmp .Lhash_check
.Lhash_loop:
    movzx edx, byte ptr [rdi + rcx]
    xor rax, rdx
    imul rax, r8
    inc rcx
.Lhash_check:
    cmp rcx, rsi
    jl .Lhash_loop
    ret
string_hash_end:

.globl count_vowels
.type count_vowels, @function
count_vowels:
    xor eax, eax
    xor ecx, ecx
    jmp .Lvowels_check
.Lvowels_loop:
    movzx edx, byte ptr [rdi + rcx]
    cmp dl, 97
    sete r8b
    movzx r8, r8b
    add rax, r8
    cmp dl, 101
    sete r8b
    movzx r8, r8b
    add rax, r8
    cmp dl, 105
    sete r8b
    movzx r8, r8b
    add rax, r8
    cmp dl, 111
    sete r8b
    movzx r8, r8b
    add rax, r8
    cmp dl, 117
    sete r8b
    movzx r8, r8b
    add rax, r8
    inc rcx
.Lvowels_check:
    cmp rcx, rsi
    jl .Lvowels_loop
    ret
count_vowels_end:

.globl reverse_chars
.type reverse_chars, @function
reverse_chars:
    xor ecx, ecx
    mov rdx, rsi
    shr rdx, 1
    jmp .Lreverse_check
.Lreverse_loop:
    lea r8, [rsi - 1]
    sub r8, rcx
    movzx eax, byte ptr [rdi + rcx]
    movzx r9d, byte ptr [rdi + r8]
    mov byte ptr [rdi + rcx], r9b
    mov byte ptr [rdi + r8], al
    inc rcx
.Lreverse_check:
    cmp rcx, rdx
    jb .Lreverse_loop
    ret
reverse_chars_end:
.section .note.GNU-stack,"",@progbits
