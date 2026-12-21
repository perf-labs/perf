// Binary optimization: peephole, branch folding, and hot/cold layout.
// REQUIRES: x86_64, gcc
// RUN: gcc -O3 -std=c17 %s -o %t.bin
// RUN: perf profile -f hot -e duration_time --json %t.hot.json -- %t.bin
// RUN: perf optimize %t.bin --list -- %t.hot.json
// RUN: perf optimize %t.bin --output %t.opt --opt peephole,branch --json %t.report.json -- %t.hot.json
// RUN: %t.opt
// RUN: perf optimize %t.bin --output %t.layout.opt --opt layout,align --layout.align=64 -- %t.hot.json
// RUN: %t.layout.opt
// RUN: python3 -c "import json; p=json.load(open('%t.report.json'))['peephole']; assert all(p[k] >= 1 for k in ('mov_self','movabs','nop_norm','lea_self','xchg_self','shift_zero')), p; print('OPTIMIZED')"
// TIP: pin peephole,branch,layout,align via --opt; add --dry-run or --json to inspect rewrites

#if defined(__GNUC__)
#define SAMPLE_NOINLINE __attribute__((noinline))
#else
#define SAMPLE_NOINLINE
#endif

SAMPLE_NOINLINE long load_const(void) {
    long r;
    __asm__ volatile("movabs $0x1234, %0" : "=r"(r));
    return r;
}

SAMPLE_NOINLINE long movself(long x) {
    __asm__ volatile("mov %0, %0" : "+r"(x));
    return x;
}

SAMPLE_NOINLINE long leaself(long x) {
    __asm__ volatile("lea (%0), %0" : "+r"(x));
    return x;
}

SAMPLE_NOINLINE long xchgself(long x) {
    __asm__ volatile(".byte 0x48, 0x87, 0xc0" : "+r"(x));
    return x;
}

SAMPLE_NOINLINE long shiftzero(long x) {
    __asm__ volatile("shl $0, %0" : "+r"(x));
    return x;
}

SAMPLE_NOINLINE void nopnorm(void) {
    __asm__ volatile(".byte 0x66, 0x66, 0x90");
}

SAMPLE_NOINLINE void jmpnext(void) { __asm__ volatile("jmp 1f\n1:"); }

SAMPLE_NOINLINE int hot(int n) {
    int s = 0;
    for (int i = 0; i < n; ++i) {
        s += i;
    }
    return s;
}

SAMPLE_NOINLINE int cold(int n) { return n + 1; }

int main(void) {
    volatile long a = load_const();
    volatile long b = movself(a);
    volatile long c = leaself(b);
    volatile long d = xchgself(c);
    volatile long e = shiftzero(d);
    volatile int h = hot(100);
    volatile int cold_value = cold(1);
    jmpnext();
    nopnorm();
    const volatile long total = a + b + c + d + e + h + cold_value;
    (void)total;
    return 0;
}
