// The MIT License (MIT)
//
// Copyright (c) 2026 Kris Jusiak <kris@jusiak.net>
//
// Permission is hereby granted, free of charge, to any person obtaining a copy
// of this software and associated documentation files (the "Software"), to deal
// in the Software without restriction, including without limitation the rights
// to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
// copies of the Software, and to permit persons to whom the Software is
// furnished to do so, subject to the following conditions:
//
// The above copyright notice and this permission notice shall be included in all
// copies or substantial portions of the Software.
//
// THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
// IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
// FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
// AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
// LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
// OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
// SOFTWARE.

// THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
// IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
// FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
// AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHERWISE
// ARISING FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER
// DEALINGS IN THE SOFTWARE.
// REQUIRES: x86_64, rustc, topdown, pmu
// RUN: rustc --edition 2021 --emit=obj --crate-type lib -C panic=abort -C opt-level=3 topdown.rs -o topdown.rs.o
// RUN: perf benchmark topdown.rs.o:bad_speculations --data.arg0=50000 -m latency -e 'topdown-*' -n bad_speculations --icache=hot --itlb=hot --config.backend.samples=2 --config.backend.iterations=3 --config.thread.affinity=none --json > topdown.bad_speculations.json
// RUN: perf benchmark topdown.rs.o:frontend_bound --data.arg0=100 --data.arg1=7 -m latency -e 'topdown-*' -n frontend_bound --icache=hot --itlb=hot --config.backend.samples=2 --config.backend.iterations=3 --config.thread.affinity=none --json > topdown.frontend_bound.json
// RUN: perf view -e 'topdown-*' -g name --stat median -- topdown.bad_speculations.json topdown.frontend_bound.json
// TIP: the dominant slot names the next experiment: bad_speculations -> branch layout/cmov, frontend_bound -> code size/alignment, backend_bound -> cache/TLB or ports, retiring -> IPC/ports; no topdown events on this PMU? use -e cycles,instructions,@ipc

#[inline(never)]
#[no_mangle]
pub extern "C" fn retiring(n: usize) -> u64 {
    let (mut s0, mut s1, mut s2, mut s3) = (0u64, 0u64, 0u64, 0u64);
    let mut i = 0usize;
    while i + 3 < n {
        let j = i as u64;
        s0 = s0.wrapping_add(j.wrapping_mul(0x9e37_79b9_7f4a_7c15));
        s1 = s1.wrapping_add((j + 1).wrapping_mul(0xbf58_476d_1ce4_e5b9));
        s2 = s2.wrapping_add((j + 2).wrapping_mul(0x94d0_49bb_1331_11eb));
        s3 = s3.wrapping_add((j + 3).wrapping_mul(0x9e37_79b9_7f4a_7c15));
        i += 4;
    }
    (s0 + s1) + (s2 + s3)
}

#[inline(never)]
#[no_mangle]
pub extern "C" fn bad_speculations(n: usize) -> u64 {
    #[inline(never)]
    fn even_path(v: u64) -> u64 {
        v.wrapping_mul(3).wrapping_add(1)
    }
    #[inline(never)]
    fn odd_path(v: u64) -> u64 {
        v.wrapping_mul(7).wrapping_sub(1)
    }
    let mut acc = 0u64;
    let mut state = 0x9e37_79b9_7f4a_7c15u64;
    let mut i = 0usize;
    while i < n {
        state ^= state << 13;
        state ^= state >> 7;
        state ^= state << 17;
        if state & 1 == 0 {
            acc = acc.wrapping_add(even_path(state));
        } else {
            acc = acc.wrapping_add(odd_path(state));
        }
        i += 1;
    }
    acc
}

#[inline(never)]
#[no_mangle]
pub extern "C" fn frontend_bound(n: usize, x: u64) -> u64 {
    #[inline(never)]
    fn stage0(x: u64) -> u64 {
        x.wrapping_add(1)
    }
    #[inline(never)]
    fn stage1(x: u64) -> u64 {
        x.wrapping_add(2)
    }
    #[inline(never)]
    fn stage2(x: u64) -> u64 {
        x.wrapping_add(3)
    }
    #[inline(never)]
    fn stage3(x: u64) -> u64 {
        x.wrapping_add(4)
    }
    #[inline(never)]
    fn stage4(x: u64) -> u64 {
        x.wrapping_add(5)
    }
    #[inline(never)]
    fn stage5(x: u64) -> u64 {
        x.wrapping_add(6)
    }
    #[inline(never)]
    fn stage6(x: u64) -> u64 {
        x.wrapping_add(7)
    }
    #[inline(never)]
    fn stage7(x: u64) -> u64 {
        x.wrapping_add(8)
    }
    let mut acc = x;
    let mut i = 0usize;
    while i < n {
        acc = stage0(acc);
        acc = stage1(acc);
        acc = stage2(acc);
        acc = stage3(acc);
        acc = stage4(acc);
        acc = stage5(acc);
        acc = stage6(acc);
        acc = stage7(acc);
        acc = stage0(acc);
        acc = stage1(acc);
        acc = stage2(acc);
        acc = stage3(acc);
        acc = stage4(acc);
        acc = stage5(acc);
        acc = stage6(acc);
        acc = stage7(acc);
        i += 1;
    }
    acc
}

#[inline(never)]
#[no_mangle]
pub extern "C" fn backend_bound(n: usize) -> u64 {
    let divisor = (n as u64) | 1;
    let mut sum = 0u64;
    let mut i = 0usize;
    while i < n {
        let value = (i as u64).wrapping_mul(0x9e37_79b9_7f4a_7c15).wrapping_add(1);
        sum = sum.wrapping_add(value / divisor);
        i += 1;
    }
    sum
}
