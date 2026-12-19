.text
.globl harness_tiny
.type harness_tiny, @function
harness_tiny:
  lea 1(%rdi), %eax
  ret
.size harness_tiny, .-harness_tiny
