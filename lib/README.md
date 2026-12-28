<!--
The MIT License (MIT)

Copyright (c) 2026 Kris Jusiak <kris@jusiak.net>

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
-->

# Code Markers

`PERF_LABEL(name)` marks a point in a program.

| Property     | Value                                            |
| ------------ | ------------------------------------------------ |
| Instructions | Zero                                             |
| ELF artifact | One `(address, name)` pair in `.perf.label`      |
| Consumers    | `perf benchmark`, `perf analyze`; `perf profile` |

| Language | File                        | Marker               |
| -------- | --------------------------- | -------------------- |
| C / C++  | [`perf.h`](perf/perf.h)     | `PERF_LABEL(name)`   |
| Rust     | [`perf.rs`](perf/perf.rs)   | `perf_label!(name)`  |
| Zig      | [`perf.zig`](perf/perf.zig) | `perf_label("name")` |

C/C++ includes [`perf/perf.h`](perf/perf.h) with `-I lib`, or copies the header next
to the source. Rust and Zig copy the single header next to the source.

## Example

One `loop_begin` / `loop_end` pair makes the loop a measurable **region**
without measuring the rest of the function.

```c
#include "perf/perf.h"

int work(int n) {
    auto s = 1;
    PERF_LABEL(loop_begin);
    for (int i = 0; i < n; i++) {
      s = s * 3 + i;
    }
    PERF_LABEL(loop_end);
    return s;
}
```

Save the same code as `work.cpp` for C++ (e.g. `auto work(int n) -> int` with
`auto s = 1;`).

```rust
include!("perf.rs");

#[no_mangle]
pub extern "C" fn work(n: i32) -> i32 {
    let mut s: i32 = 1;
    perf_label!(loop_begin);
    for i in 0..n {
        s = s * 3 + i;
    }
    perf_label!(loop_end);
    s
}
```

```zig
const perf = @import("perf.zig");

export fn work(n: i32) i32 {
    var s: i32 = 1;
    perf.perf_label("loop_begin");
    var i: i32 = 0;
    while (i < n) : (i += 1) {
        s = s * 3 + i;
    }
    perf.perf_label("loop_end");
    return s;
}
```

## Build

Build an object file for `perf benchmark`. No driver, `main`, `noinline`,
`volatile`, sink, or position-independent flag is needed.

| Language | Build                                                                                            |
| -------- | ------------------------------------------------------------------------------------------------ |
| C        | `gcc -O2 -I lib -c -o work_c.o work.c`                                                           |
| C++      | `g++ -O2 -I lib -c -o work_cpp.o work.cpp` (same `perf.h`)                                       |
| Rust     | `cp lib/perf/perf.rs . && rustc --crate-type staticlib -C panic=abort -O -o work_rust.a work.rs` |
| Zig      | `cp lib/perf/perf.zig . && zig build-obj work.zig -O ReleaseFast`                                |

## Usage

```sh
objdump -s -j .perf.label work_c.o # print
objcopy --remove-section=.perf.label work_c.o # remove (does not affect linking or execution)
```

```sh
perf benchmark work_c.o --list # every label and function
perf benchmark work_c.o:loop --list # regex filter
perf benchmark work_c.o:work -m latency -e cycles,instructions
perf benchmark work_c.o:loop_begin..loop_end -m latency -e cycles
perf benchmark work_rust.a:work -m latency -e cycles
```

For a live profile, link the object into any application that already calls it.
The application is ordinary code; no benchmark attribute or source change is
added.

```sh
perf profile -f work -e cycles -- ./app
perf profile -f loop_begin -e cycles --json --output p.json -- ./app
```

## Resources

- [c](https://en.cppreference.com/w/c) - C language reference
- [cpp](https://en.cppreference.com/w/cpp) - C++ language reference
- [rust](https://doc.rust-lang.org/reference/) - Rust language reference
- [zig](https://ziglang.org/documentation/master/) - Zig language documentation
