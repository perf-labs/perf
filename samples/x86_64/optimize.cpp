// Binary optimization: peephole, branch folding, and hot/cold layout.
// REQUIRES: x86_64, g++
// RUN: g++ -O3 -std=c++20 %s -o %t.bin
// RUN: perf profile -f hot -e duration_time --json %t.hot.json -- %t.bin
// RUN: perf optimize %t.bin --list -- %t.hot.json
// RUN: perf optimize %t.bin --output %t.opt --opt peephole,branch --json %t.report.json -- %t.hot.json
// RUN: %t.opt
// RUN: perf optimize %t.bin --output %t.layout.opt --opt layout,align --layout.align=64 -- %t.hot.json
// RUN: %t.layout.opt
// RUN: python3 -c "import json; p=json.load(open('%t.report.json'))['peephole']; assert all(p[k] >= 1 for k in ('mov_self','movabs','nop_norm','lea_self','xchg_self','shift_zero')), p; print('OPTIMIZED')"
// TIP: pin peephole,branch,layout,align via --opt; add --dry-run or --json to inspect rewrites

[[gnu::noinline]] auto load_const() -> long {
    long r{};
    __asm__ volatile("movabs $0x1234, %0" : "=r"(r));
    return r;
}

[[gnu::noinline]] auto movself(long x) noexcept -> long {
    __asm__ volatile("mov %0, %0" : "+r"(x));
    return x;
}

[[gnu::noinline]] auto leaself(long x) noexcept -> long {
    __asm__ volatile("lea (%0), %0" : "+r"(x));
    return x;
}

[[gnu::noinline]] auto xchgself(long x) noexcept -> long {
    __asm__ volatile(".byte 0x48, 0x87, 0xc0" : "+r"(x));
    return x;
}

[[gnu::noinline]] auto shiftzero(long x) noexcept -> long {
    __asm__ volatile("shl $0, %0" : "+r"(x));
    return x;
}

[[gnu::noinline]] void nopnorm() { __asm__ volatile(".byte 0x66, 0x66, 0x90"); }

[[gnu::noinline]] void jmpnext() { __asm__ volatile("jmp 1f\n1:"); }

[[gnu::noinline]] auto hot(int n) -> int {
    int s = 0;
    for (int i = 0; i < n; ++i) {
        s += i;
    }
    return s;
}

[[gnu::noinline]] auto cold(int n) noexcept -> int { return n + 1; }

auto main() -> int {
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
    static_cast<void>(total);
    return 0;
}
