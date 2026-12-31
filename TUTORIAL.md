# Tutorial

A hands-on tour of `perf-labs/perf` on x86-64 Linux. Every command below is
copy-paste ready. Output blocks were captured on one host; addresses, run ids,
and timings will differ on yours. Blocks are abridged to the columns and rows
needed to make the point; the default config sweep can print additional config
columns.

- Host: x86-64 Linux. `duration_time` works without PMU access; hardware events
  need user-space `rdpmc`.
- Toolchain: GCC/G++, Rust, Zig, `llvm-mca`, Python 3.12+
- Build: `-O3` (Rust `-C opt-level=3`, Zig `-O ReleaseFast`)

| Goal                         | Reference                           |
| ---------------------------- | ----------------------------------- |
| Use the CLI                  | [CLI reference](bin/README.md)      |
| Script from Python           | [Python API](src/README.md#api)     |
| Mark regions in code         | [Code markers](lib/README.md)       |
| Follow the full method       | [Skills](skills/README.md)          |
| Study real microarchitecture | [Studies](studies/README.md)        |
| Run standalone examples      | [x86-64 examples](examples/x86_64/) |
| Find papers and manuals      | [Further reading](#further-reading) |

---

> [!NOTE]
> `perf` here means the perf-labs commands. Linux's `perf` dispatches to
> `perf-<command>` on `PATH`; in a source checkout either `pip install .` or put
> `bin/` on `PATH`. The long forms (`perf-benchmark`, `perf-analyze`, …) work
> without linux-perf.
>
> Python blocks assume `import perf`; blocks that use pandas also import it.
> Shell blocks assume the `perf-lab/` workspace created in
> [Workspace setup](#workspace-setup) as the working directory. CLI tables are
> Markdown, so they pipe cleanly and paste into documents.

Conventions used throughout this tutorial:

- No hardcoded test vectors in sources. Inputs come from `--data`, `argv`,
  or the harness heap. A function takes what it measures through registers
  and memory; exploration fills the rest symbolically.
- No `volatile` sink, no `noinline`, no PIE flag, no synthetic `main` in an
  object benchmark. The harness calls the object directly. A live `profile`
  driver is ordinary application code that returns its result.
- Every build uses `-O3`. The measured code is the optimized code.

## Workspace setup

```sh
# Marker headers come from the source checkout; skip the clone if you
# already have one.
git clone --depth 1 https://github.com/perf-labs/perf.git perf-src
mkdir -p perf-lab && cd perf-lab
pip install perf-labs   # or: pip install ../perf-src
cp -r ../perf-src/lib/perf .
perf system info
```

The copy puts `perf.h`, `perf.rs`, and `perf.zig` under `perf/`, where the
sources below include or import them. The installed package ships its defaults
and `@metric` aliases in `src/perf/cfg.ini`; no local copy is needed. That config
also sets the default `[compare] event`, so comparison examples pass `-e`
explicitly for the metrics they compare. To customize defaults for
your project or user, create a local `.perfconfig` containing only the keys to
override; the first one found walking up from the current directory wins (the
search stops at `$HOME`, with `~/.perfconfig` as fallback). Commands accepting
`--config` also take a JSON object or perfconfig INI section, inline JSON, or
`-` for stdin, with `--config.KEY=VALUE` overrides winning. See
[Config reference](src/README.md#config). The build block at the end of
this section compiles every file with `-O3`.

File `fizz_c.c` — C free function with zero-instruction markers:

```c
#include "perf/perf.h"

int fizz_buzz(int n) {
    PERF_LABEL(fizz_begin);
    int r = 0;
    if (n % 15 == 0) r = 3;
    else if (n % 3 == 0) r = 1;
    else if (n % 5 == 0) r = 2;
    PERF_LABEL(fizz_end);
    return r;
}
```

File `fizz_cpp.cpp` — C++ free function, same logic:

```cpp
#include <perf/perf.h>

extern "C" auto fizz_buzz(int n) -> int {
    PERF_LABEL(fizz_begin);
    auto r = 0;
    if (n % 15 == 0) {
        r = 3;
    } else if (n % 3 == 0) {
        r = 1;
    } else if (n % 5 == 0) {
        r = 2;
    }
    PERF_LABEL(fizz_end);
    return r;
}
```

File `fizz_rs.rs` — Rust free function, same logic:

```rust
include!("perf/perf.rs");

#[no_mangle]
pub extern "C" fn fizz_buzz(n: i32) -> i32 {
    perf_label!(fizz_begin);
    let r = if n % 15 == 0 {
        3
    } else if n % 3 == 0 {
        1
    } else if n % 5 == 0 {
        2
    } else {
        0
    };
    perf_label!(fizz_end);
    r
}
```

File `fizz_zig.zig` — Zig exported function, same logic:

```zig
const perf = @import("perf/perf.zig");

export fn fizz_buzz(n: i32) i32 {
    perf.perf_label("fizz_begin");
    var r: i32 = 0;
    if (@rem(n, 15) == 0) {
        r = 3;
    } else if (@rem(n, 3) == 0) {
        r = 1;
    } else if (@rem(n, 5) == 0) {
        r = 2;
    }
    perf.perf_label("fizz_end");
    return r;
}
```

File `fizz.s` — Intel-syntax assembly source, one region with a trailing label:

```asm
.text
.globl fizz_buzz
.type fizz_buzz, @function
fizz_buzz:
  mov ecx, edi
  mov eax, ecx
  cdq
  mov r8d, 15
  idiv r8d
  test edx, edx
  jne not15
  mov eax, 3
  ret
not15:
  mov eax, ecx
  cdq
  mov r8d, 3
  idiv r8d
  test edx, edx
  jne not3
  mov eax, 1
  ret
not3:
  mov eax, ecx
  cdq
  mov r8d, 5
  idiv r8d
  test edx, edx
  jne none
  mov eax, 2
  ret
none:
  xor eax, eax
  ret
fizz_end:
.size fizz_buzz, .-fizz_buzz
```

File `sort_cpp.cpp` — insertion sort over a caller-provided buffer.
No embedded array. The buffer and its length arrive in `rdi` and `rsi`:

```cpp
#include <perf/perf.h>

extern "C" auto sort_bench(unsigned long *a, unsigned long n) -> unsigned long {
    PERF_LABEL(sort_begin);
    for (unsigned long i = 1; i < n; ++i) {
        auto key = a[i];
        auto j = i;
        while (j > 0 && a[j - 1] > key) {
            a[j] = a[j - 1];
            --j;
        }
        a[j] = key;
    }
    PERF_LABEL(sort_end);
    return a[0];
}
```

File `sort_rs.rs` — same insertion sort in Rust with raw pointers so the
object links without a panic handler. No embedded array:

```rust
include!("perf/perf.rs");

#[no_mangle]
pub extern "C" fn sort_bench(a: *mut u64, n: u64) -> u64 {
    perf_label!(sort_begin);
    unsafe { sort_body(a, n) };
    perf_label!(sort_end);
    unsafe { *a }
}

unsafe fn sort_body(a: *mut u64, n: u64) {
    let mut i: u64 = 1;
    while i < n {
        let key = *a.add(i as usize);
        let mut j = i;
        while j > 0 && *a.add((j - 1) as usize) > key {
            *a.add(j as usize) = *a.add((j - 1) as usize);
            j -= 1;
        }
        *a.add(j as usize) = key;
        i += 1;
    }
}
```

File `counter.cpp` — a member-like function that takes an explicit object
pointer in `rdi` and a trip count in `rsi`. The two `long` fields live at the
pointer the harness owns. No global, no setup, no teardown:

```cpp
#include <perf/perf.h>

struct Counter {
    long value;
    long step;
};

auto counter_member(Counter *c, long n) -> long {
    PERF_LABEL(member_begin);
    auto s = 0L;
    for (long i = 0; i < n; ++i) {
        s += c->value;
        c->value += c->step;
    }
    PERF_LABEL(member_end);
    return s;
}
```

File `hash_cpp.cpp` — `std::unordered_map` lookup. The table is built once by
`hash_setup`; the lookup key arrives in `rdi`. `HASH_N` names the workload
size so it is visible and changeable in one place:

```cpp
#include <perf/perf.h>
#include <unordered_map>

static constexpr long HASH_N = 256;
static std::unordered_map<long, long> table;

void hash_setup() {
    table.clear();
    for (long i = 0; i < HASH_N; ++i) {
        table.emplace(i, i * 3);
    }
}

extern "C" auto hash_lookup(long n) -> long {
    PERF_LABEL(hash_begin);
    const auto it = table.find(n);
    const auto r = it == table.end() ? -1 : it->second;
    PERF_LABEL(hash_end);
    return r;
}
```

File `hash_rs.rs` — `HashMap` lookup with the same shape:

```rust
include!("perf/perf.rs");

use std::collections::HashMap;
use std::sync::LazyLock;

const HASH_N: i64 = 256;
static TABLE: LazyLock<HashMap<i64, i64>> =
    LazyLock::new(|| (0..HASH_N).map(|i| (i, i * 3)).collect());

#[no_mangle]
pub extern "C" fn hash_lookup(n: i64) -> i64 {
    perf_label!(hash_begin);
    let r = TABLE.get(&n).copied().unwrap_or(-1);
    perf_label!(hash_end);
    r
}
```

File `branch.s` — an unpredictable branch. The input arrives in `rdi`:

```asm
.text
.globl branchy
.type branchy, @function
branchy:
  cmp edi, 0
  jne odd
  mov eax, 1
  ret
odd:
  mov eax, 2
  ret
branchy_end:
.size branchy, .-branchy
```

File `sum_v1.cpp` — one accumulator, one dependency chain:

```cpp
#include <perf/perf.h>

extern "C" auto work(int n) -> int {
    PERF_LABEL(work_begin);
    auto s = 0;
    for (int i = 0; i < n; ++i) {
        s = s * 3 + i;
    }
    PERF_LABEL(work_end);
    return s;
}
```

File `sum_v2.cpp` — two independent accumulators, same result shape:

```cpp
#include <perf/perf.h>

extern "C" auto work(int n) -> int {
    PERF_LABEL(work_begin);
    auto a = 0;
    auto b = 0;
    auto i = 0;
    for (; i + 1 < n; i += 2) {
        a = a * 3 + i;
        b = b * 3 + i + 1;
    }
    if (i < n) {
        a = a * 3 + i;
    }
    PERF_LABEL(work_end);
    return a + b;
}
```

File `peep.s` and file `peep_main.c` — a binary with redundant instructions:

```asm
.intel_syntax noprefix
.text
.globl peep
.type peep, @function
peep:
  mov eax, edi
  mov eax, eax
  lea rax, [rax]
  shl eax, 0
  add eax, 1
  ret
.size peep, .-peep
```

```c
extern int peep(int);

int main(void) { return peep(41); }
```

File `work.cpp` — a small application function for live profiling, with
region markers and no sink:

```cpp
#include <perf/perf.h>

extern "C" auto work(int n) -> int {
    PERF_LABEL(work_begin);
    auto s = 0;
    for (auto i = 0; i < n; ++i) {
        s = s * 3 + i;
    }
    PERF_LABEL(work_end);
    return s;
}
```

File `work_main.cpp` — an ordinary driver. Counts come from `argv`; the
result is returned, never sunk through `volatile`:

```cpp
#include <cstdlib>

extern "C" auto work(int n) -> int;

auto main(int argc, char **argv) -> int {
    const auto outer = argc > 1 ? std::atoi(argv[1]) : 100;
    const auto inner = argc > 2 ? std::atoi(argv[2]) : 1000;
    auto sum = 0;
    for (auto i = 0; i < outer; ++i) {
        sum += work(inner);
    }
    return sum != 0 ? 0 : 1;
}
```

Build everything with `-O3`:

```sh
gcc -O3 -I . -c -o fizz_c.o fizz_c.c
g++ -O3 -I . -c -o fizz_cpp.o fizz_cpp.cpp
g++ -O3 -I . -c -o sort_cpp.o sort_cpp.cpp
g++ -O3 -I . -c -o counter.o counter.cpp
g++ -O3 -I . -c -o hash_cpp.o hash_cpp.cpp
g++ -O3 -I . -c -o sum_v1.o sum_v1.cpp
g++ -O3 -I . -c -o sum_v2.o sum_v2.cpp
g++ -O3 -I . -c -o work.o work.cpp
g++ -O3 -c -o work_main.o work_main.cpp
g++ -O3 -o work work_main.o work.o
rustc --edition=2021 -C opt-level=3 --crate-type=lib --emit=obj -o fizz_rust.o fizz_rs.rs
rustc --edition=2021 -C opt-level=3 --crate-type=lib --emit=obj -o sort_rust.o sort_rs.rs
rustc --edition=2021 -C opt-level=3 --crate-type=cdylib -o libhash_rust.so hash_rs.rs
zig build-obj -O ReleaseFast -femit-bin=fizz_zig.o fizz_zig.zig
gcc -O3 -fPIE -pie -o peep peep.s peep_main.c
```

> [!TIP]
> Use the exact target name printed by `--list`. C++ names are demangled
> (`counter_member(Counter*, long)`, `hash_setup()`); Rust `#[no_mangle]`
> names are plain (`fizz_buzz`). The target is always one `CODE` argument.

## Host characterization and stabilization

### Host inventory

```sh
perf system info -e cpu,core,freq,L1d,L2,L3
```

| cpu  | core  | freq   | L1d  | L2     | L3   |
| :--- | :---- | :----- | :--- | :----- | :--- |
| 0.00 | 0.00  | 4.6Ghz | 48Kb | 1.25Mb | 24Mb |
| 1.00 | 4.00  | 4.6Ghz | 48Kb | 1.25Mb | 24Mb |
| 2.00 | 8.00  | 4.7Ghz | 48Kb | 1.25Mb | 24Mb |
| 3.00 | 12.00 | 4.7Ghz | 48Kb | 1.25Mb | 24Mb |
| 4.00 | 16.00 | 4.6Ghz | 48Kb | 1.25Mb | 24Mb |
| 5.00 | 20.00 | 4.6Ghz | 48Kb | 1.25Mb | 24Mb |
| 6.00 | 28.00 | 3.5Ghz | 32Kb | 2Mb    | 24Mb |
| 7.00 | 29.00 | 3.5Ghz | 32Kb | 2Mb    | 24Mb |
| 8.00 | 30.00 | 3.5Ghz | 32Kb | 2Mb    | 24Mb |
| 9.00 | 31.00 | 3.5Ghz | 32Kb | 2Mb    | 24Mb |

The hybrid cores differ: CPUs 0–5 report 48 KiB L1d and 1280 KiB L2; CPUs 6–9
report 32 KiB L1d and 2048 KiB L2. Pin one CPU and stay there.

```py
import perf

perf.system.info(event=["cpu", "core", "L1d", "L2", "L3"])
```

`perf.system.info()` returns a pandas frame; it is read-only. See
[`perf system info`](bin/README.md#perf-system-info).

### Host tuning

`perf system status` is read-only; it prints the value the profile would set,
not a “tuned/untuned” verdict. `--dry-run` shows the plan without `sudo` or
writes. `--user` limits `status` and `tune` to settings available without sudo
and never escalates privileges.

```sh
perf system status --profile=latency
```

| setting            | path                                                               | status                                       |
| :----------------- | :----------------------------------------------------------------- | :------------------------------------------- |
| aslr               | /proc/sys/kernel/randomize_va_space                                | off                                          |
| governor           | /sys/devices/system/cpu/cpu*/cpufreq/scaling_governor              | performance                                  |
| energy_performance | /sys/devices/system/cpu/cpu*/cpufreq/energy_performance_preference | performance                                  |
| cpu_frequency      | /sys/devices/system/cpu/cpu*/cpufreq/scaling_{min,max}_freq        | 4.6GHz..4.6GHz;4.7GHz..4.7GHz;3.5GHz..3.5GHz |
| turbo              | /sys/devices/system/cpu/intel_pstate/no_turbo                      | off                                          |
| rdpmc              | /sys/devices/*/rdpmc                                               | on                                           |
| smt                | /sys/devices/system/cpu/smt/control                                | off                                          |
| ...                |                                                                    |                                              |

```sh
perf system tune --profile=latency --profile.aslr=true --dry-run
```

| setting  | path                                                  | before      | after       |
| :------- | :---------------------------------------------------- | :---------- | :---------- |
| aslr     | /proc/sys/kernel/randomize_va_space                   | off         | on          |
| governor | /sys/devices/system/cpu/cpu*/cpufreq/scaling_governor | performance | performance |
| turbo    | /sys/devices/system/cpu/intel_pstate/no_turbo         | on          | off         |
| smt      | /sys/devices/system/cpu/smt/control                   | on          | off         |
| ...      |                                                       |             |             |

Capture the current values, then apply and restore:

```sh
perf system status --json > current.json  # snapshot before tuning
perf system tune --profile=latency      # writes; may re-exec through sudo
perf system tune --profile=current.json # restore the snapshot
```

| Profile       | Use                                                               |
| ------------- | ----------------------------------------------------------------- |
| `performance` | shared default: performance governor, max frequency, `rdpmc` on   |
| `latency`     | low jitter: turbo/SMT off, isolation, watchdogs/THP/NUMA off      |
| `throughput`  | sustained: turbo/SMT on, THP always, `swappiness=10`              |
| `powersave`   | low power: powersave governor, power EPP, min frequency, no turbo |

There is no hidden rollback state: `status --json > current.json` writes the
current values as a profile, and `tune --profile=current.json` applies them
later. A JSON profile merges over the stock settings, and
`--profile.KEY=VALUE` wins over both:

```sh
perf system tune --profile=latency.json --profile.aslr=true --dry-run
```

See [profiles and settings](bin/README.md#profiles). Every system command accepts
`--json` and `--output FILE` (writes to stdout by default);
`perf system info -e 'L*'` selects columns by wildcard.

> [!WARNING]
> Tuning changes the machine. Save the current profile once, use one profile for
> baseline and candidate, and restore your snapshot afterwards. Never change
> governor, frequency, SMT, THP, affinity, or kernel between A and B.

For distribution-level low-latency tuning beyond these profiles, see the
[RHEL Optimization Guide](https://docs.redhat.com/en/documentation/red_hat_enterprise_linux_for_real_time/10/pdf/optimizing_rhel_for_real_time_for_low_latency_operation/Red_Hat_Enterprise_Linux_for_Real_Time-10-Optimizing_RHEL_for_Real_Time_for_low_latency_operation-en-US.pdf).

```py
perf.system.status(profile="latency")
perf.system.tune(profile="latency", dry_run=True)
# perf.system.tune(profile="latency")  # writes; may sudo
```

### Known-answer validation

`perf system test` measures the host and compares against documented/model
values. It needs user-space `rdpmc`, like every hardware event.

```sh
perf system test
```

| property                     | measured | documented | unit               | delta  | status | detail                                  | source    |
| :--------------------------- | :------- | :--------- | :----------------- | :----- | :----- | :-------------------------------------- | :-------- |
| Clock                        | 3.2762   | 4.6        | GHz                | -28.78 | ok     | within the documented range             | cpufreq   |
| Decode width                 | 5.9978   | 6.0        | µops/cycle         |        | ok     | measured                                | counter   |
| Reorder buffer               | 448.0    |            | entries            |        | ok     | not detected                            | asm       |
| Integer ALU throughput       | 4.1634   | 5.0        | ops/cycle          | -16.73 | ok     | within 1.25                             | uops.info |
| Floating-point throughput    | 1.992    | 2.0        | ops/cycle          | -0.4   | ok     | within 0.50                             | uops.info |
| Branch prediction accuracy   | 90.6933  |            | %                  |        | ok     | predictable misses 9.3%                 | counter   |
| Branch misprediction penalty | 11.1738  |            | cycles             |        | ok     | within the expected misprediction range | counter   |
| BTB entries                  | 4096.0   |            | entries            |        | ok     | not detected                            | asm       |
| TLBd capacity                | 96.0     |            | entries            |        | ok     | not detected                            | asm       |
| TLBd miss                    | 18.8594  |            | cycles/load        |        | ok     | cold minus hot TLB load                 | sanity    |
| L1d size                     | 48.0     | 48.0       | KB                 | 0.0    | ok     | sysfs                                   | sysfs     |
| L1d load                     | 4.9531   | 5.0        | cycles/load        | -0.94  | ok     | dependent pointer chase; within 1.25    | uops.info |
| ...                          |          |            |                    |        |        |                                         |           |
| divss                        | 11.0312  | 11.0       | cycles/instruction | 0.28   | ok     | latency; throughput 4; uops 1           | uops.info |
| sqrtss                       | 12.0312  | 12.0       | cycles/instruction | 0.26   | ok     | latency; throughput 3; uops 1           | uops.info |
| paddd                        | 1.0      | 1.0        | cycles/instruction | 0.0    | ok     | latency; throughput 0.33; uops 1        | uops.info |

All checks were `ok` here; the command exits zero only when every check is
`ok`. Clock is compared against the effective `scaling_max_freq`, so a host with
turbo disabled is checked against its non-turbo ceiling. It took about 90
seconds. See [`perf system test`](bin/README.md#perf-system-test).

```py
checks = perf.system.test(cpu=0)
checks.head()
checks.attrs["ok"]  # True only if every check is within range
```

> [!NOTE]
> `duration_time` uses `rdtsc` and works without the PMU. Benchmark memory
> events (`peak-rss`, `rss`, …) read `/proc/self/status` and also need no PMU.
> Every other event uses `rdpmc`; `perf system tune --profile=latency` enables
> user-space `rdpmc`. `null` means “could not read”, never zero.

## Initial measurements

### Clock-read latency

```sh
perf benchmark rdtsc -m latency -e duration_time |
  perf view -g 'mode' -e 'duration_time/operations' --stat min,median,p90,p99
```

| mode    | stat   | duration_time/operations |
| :------ | :----- | :----------------------- |
| latency | min    | 6.10ns                   |
| latency | median | 7.89ns                   |
| latency | p90    | 8.48ns                   |
| latency | p99    | 8.63ns                   |

`rdtsc` is a raw asm snippet. `duration_time` is nanoseconds from `rdtsc`; no
PMU needed. `perf view` collapses the per-trip rows into the requested summary.
The default event comes from `src/perf/cfg.ini` (`[benchmark]`/`[profile]`); pass
`-e cycles` for core-cycle counts when user-space `rdpmc` is available.

```py
import perf

df = perf.benchmark("rdtsc", mode=["latency"], event=["duration_time"])
df["duration_time"].describe()
```

### Latency versus throughput

`latency` measures one call per loop trip and reports one row per trip.
`throughput` measures the whole loop and reports one row per sample (the minimum
of `backend.<name>.runs` runs). Same target, different question. Pass
`-m latency,throughput` to measure both against every config combination.

```sh
perf benchmark 'imul eax, 42' -m latency -e cycles,instructions |
  perf view -g 'mode' -e 'cycles,instructions,instructions/cycles' --stat min,median,p90
```

| mode    | stat   | cycles | instructions | instructions/cycles |
| :------ | :----- | :----- | :----------- | :------------------ |
| latency | min    | 2.80   | 1.00         | 0.33                |
| latency | median | 3.00   | 1.00         | 0.33                |
| latency | p90    | 3.00   | 1.00         | 0.33                |

Three cycles is the `imul` dependency latency; one instruction per operation
makes IPC look low. Latency, not throughput, is the useful number here.

```sh
perf benchmark 'mov eax, 42' -m throughput -e cycles,instructions |
  perf view -g 'mode' -e 'cycles/operations,instructions/operations' --stat min,median
```

| mode       | stat   | cycles/operations | instructions/operations |
| :--------- | :----- | :---------------- | :---------------------- |
| throughput | min    | 0.15              | 1.00                    |
| throughput | median | 0.16              | 1.00                    |

`0.15 cycles/op` is plausible for a 4–5-wide machine: `operations` is the trip
count times `config.backend.loop.count` (from `src/perf/cfg.ini`), so loop
control does not dominate.

```py
lat = perf.benchmark("imul eax, 42", mode=["latency"], event=["cycles", "instructions"])
thr = perf.benchmark(
    "mov eax, 42", mode=["throughput"], event=["cycles", "instructions"]
)
print(lat["cycles"].median())
print((thr["cycles"] / thr["operations"]).median())
print((lat["instructions"] / lat["cycles"]).median())
```

> [!IMPORTANT]
> Every rate needs a denominator. A bare `cycles` total is not a result.
> `cycles/operations`, `instructions/cycles` (IPC), `ns/operation`, and
> `p50`/`p99` are. Latency rows use `operations = 1`; throughput rows use
> `iterations × backend.loop.count`.

What is actually timed: `perf benchmark` JITs a loop around the target. `r8`
holds the trip count, `r10` is the output cursor, and `{t0}`/`{t1}` are counter
reads. A latency loop times one call per trip; a throughput loop times the whole
loop with `backend.loop.count` copies per trip. `rdpmc` reads the counters
without a syscall; `duration_time` uses `rdtsc`. Harness overhead is subtracted
differentially: the empty loop for snippets, a zero-cost `ret` stub for binary
calls. `null` counters are unread, never zero. See [How it works](src/README.md#how-it-works).

### Saving, loading, and aggregating results

```sh
perf benchmark fizz_cpp.o:fizz_buzz -n cpp -m throughput \
  -e cycles,instructions --data.arg0='[1,3,5,15]' --json > fizz_cpp.json

perf view -- fizz_cpp.json
perf view -e 'cycles/operations,instructions/operations' \
  --stat min,median,p90 -- fizz_cpp.json
perf view -g '' -s '' -- fizz_cpp.json     # raw rows
```

`--json` writes a self-describing envelope to stdout; use `--output FILE` (or
redirect with `>`, e.g. `> fizz_cpp.json`) to save it: every row repeats its
`mode`, `config`, `data`, `operations`, and measured counters. `perf view`
reads envelopes, directories of envelopes (`perf view -- results/`), pandas
`df.to_json()` tables, and piped JSON.

```py
df = perf.benchmark(
    target="fizz_cpp.o:fizz_buzz",
    name="cpp",
    mode=["throughput"],
    event=["cycles", "instructions"],
    data={"rdi": [1, 3, 5, 15]},
)
print(df.reset_index().groupby("mode")["cycles"].describe())
print(df["cycles"] / df["operations"])
```

See [perf benchmark](bin/README.md#perf-benchmark) and
[config](src/README.md#config).

## Target forms and language examples

| Target form                    | Example                                        |
| ------------------------------ | ---------------------------------------------- |
| raw asm snippet                | `perf benchmark 'imul eax, 42'`                |
| asm source label               | `perf benchmark foo.s:foo`                     |
| asm source region              | `perf benchmark fizz.s:fizz_buzz..fizz_end`    |
| object / archive free function | `perf benchmark fizz_cpp.o:fizz_buzz`          |
| binary region                  | `perf benchmark a.out:hot_begin..hot_end`      |
| binary region with offset      | `perf benchmark a.out:func..func+0x20`         |
| address range                  | `perf benchmark a.out:0x401000..0x401020`      |
| shared library symbol          | `perf benchmark ./libhash_rust.so:hash_lookup` |
| program entry point            | `perf benchmark /usr/bin/tree:main --argv DIR` |

Always list first:

```sh
perf benchmark work --list
```

| kind  | begin    | end      | size | name       |
| :---- | :------- | :------- | :--- | :--------- |
| label | 0x401164 | 0x401164 |      | work_begin |
| label | 0x40117c | 0x40117c |      | work_end   |
| func  | 0x401160 | 0x401184 | 36   | work       |
| func  | 0x401070 | 0x401095 | 37   | _start     |
| func  | 0x401040 | 0x401070 | 48   | main       |
| ...   |          |          |      |            |

`perf analyze FILE --list` lists analyzable targets; `perf profile --list --`
`PROGRAM` lists profile targets. A bare `FILE` is not a benchmark target.

`FILE` may be an executable, a relocatable object, an archive, or a shared
library. A non-PIE executable is mapped at its linked address and refused
only when that range is already taken or cannot be mapped safely; rebuild
with `-fPIE -pie` if it is refused.

### Assembly snippets: clock reads, cache loads, and branches

[`spec.s`](examples/x86_64/spec.s) collects these snippet patterns into one runnable
`lit` example with latency/throughput analysis.

| Question              | Command                                                                  |
| --------------------- | ------------------------------------------------------------------------ |
| clock read cost       | `perf benchmark rdtsc -e duration_time`                                  |
| load latency by cache | `perf benchmark 'mov rax, [rdi]' -e cycles`                              |
| branch cost           | `perf benchmark 'branch.s:branchy..branchy_end' -e cycles,branch-misses` |
| integer multiply      | `perf benchmark 'imul eax, 42' -m latency -e cycles`                     |
| raw control-flow      | `perf benchmark 'cmp edi, 1; ...'`                                       |

Cache: hot vs cold. The target is one load from an explicit address.
`dcache=hot` keeps it resident; `dcache=cold` flushes it to DRAM every
iteration:

```sh
perf benchmark 'mov rax, [rdi]' -m latency -e cycles \
  --data.rdi=0x42000000000 '--data[0x42000000000]=123' \
  --config.dcache=hot,cold --config.dtlb=hot --config.icache=hot \
  --config.itlb=hot --config.branch=predictable --config.code.align=16 \
  --config.backend.samples=20 --json > cache.json
perf view -e 'config.dcache,cycles' -g 'config.dcache' \
  --stat min,median,p90 -- cache.json
```

| config.dcache | stat   | cycles |
| :------------ | :----- | :----- |
| cold          | min    | 60.00  |
| hot           | min    | 5.00   |
| cold          | median | 229.50 |
| hot           | median | 5.00   |
| cold          | p90    | 263.00 |
| hot           | p90    | 5.00   |

```py
df = perf.benchmark(
    "mov rax, [rdi]",
    mode=["latency"],
    event=["cycles"],
    data={"rdi": 0x42000000000, "0x42000000000": 123},
    config={"dcache": ["hot", "cold"]},
)
print(df.groupby("config.dcache")["cycles"].median())
```

The memory hierarchy behind these numbers is covered in depth in [What Every
Programmer Should Know About Memory](https://www.akkadia.org/drepper/cpumemory.pdf).

Branches: predictable vs unpredictable. The values 0 and 1 replay in order
when predictable; unpredictable draws a fresh sequence per run:

```sh
perf benchmark 'branch.s:branchy..branchy_end' -m throughput \
  -e cycles,branch-misses --data.arg0='[0,1]' \
  --config.branch=predictable,unpredictable |
  perf view -e 'config.branch,branch-misses/operations,cycles/operations' \
    -g 'config.branch' --stat min,median,p90
```

| config.branch | stat   | branch-misses/operations | cycles/operations |
| :------------ | :----- | :----------------------- | :---------------- |
| predictable   | min    | 0.00                     | 0.52              |
| unpredictable | min    | 0.03                     | 1.93              |
| predictable   | median | 0.00                     | 0.54              |
| unpredictable | median | 0.03                     | 2.11              |
| predictable   | p90    | 0.00                     | 0.55              |
| unpredictable | p90    | 0.03                     | 2.25              |

The branch is real, but cheap until the predictor cannot learn it. The
mechanism is visible in `branch-misses/operations`.

```py
df = perf.benchmark(
    "branch.s:branchy..branchy_end",
    mode=["throughput"],
    event=["cycles", "branch-misses"],
    data={"rdi": [0, 1]},
    config={"branch": ["predictable", "unpredictable"]},
)
miss_rate = df["branch-misses"] / df["operations"]
print(miss_rate.groupby(df["config.branch"]).median())
```

### Assembly sources: labels and regions

```sh
perf benchmark fizz.s --list
```

| name      | position | size |
| :-------- | :------- | :--- |
| fizz_buzz | 60.00    | 109  |
| not15     | 175.00   | 92   |
| not3      | 272.00   | 92   |
| none      | 369.00   | 22   |
| fizz_end  | 400.00   | 30   |

Each label begins a span that ends at the next label, so `fizz_buzz` alone stops
before its internal branch targets. Target the region:

```sh
perf benchmark 'fizz.s:fizz_buzz..fizz_end' -n asm -m throughput \
  -e cycles,instructions --data.arg0='[1,3,5,15]' --json > fizz_asm.json
perf view -g 'data.rdi' -e 'cycles/operations,instructions/operations' \
  --stat min,median,p90 -- fizz_asm.json
```

| data.rdi      | stat   | cycles/operations | instructions/operations |
| :------------ | :----- | :---------------- | :---------------------- |
| [1, 3, 5, 15] | min    | 17.93             | 21.16                   |
| [1, 3, 5, 15] | median | 19.29             | 21.25                   |
| [1, 3, 5, 15] | p90    | 24.79             | 21.27                   |

```py
df = perf.benchmark(
    "fizz.s:fizz_buzz..fizz_end",
    name="asm",
    mode=["throughput"],
    event=["cycles", "instructions"],
    data={"rdi": [1, 3, 5, 15]},
)
```

> [!TIP]
> For branchy assembly, define one trailing label (here `fizz_end`) and target
> the whole `begin..end` region. A single `LABEL` target covers only up to the
> next label.

### C free functions

Runnable examples: [`inline.c`](examples/x86_64/inline.c) (inlining),
[`memory.c`](examples/x86_64/memory.c) (cache tiers, AoS/SoA, DWARF fields),
[`aliasing.c`](examples/x86_64/aliasing.c) (4 KiB aliasing), and
[`linalg.c`](examples/x86_64/linalg.c) (SIMD and threading).

```sh
gcc -O3 -I . -c -o fizz_c.o fizz_c.c
perf benchmark fizz_c.o:fizz --list
```

| kind  | begin    | end      | size | name       |
| :---- | :------- | :------- | :--- | :--------- |
| label | 0x401144 | 0x401144 |      | fizz_begin |
| label | 0x401172 | 0x401172 |      | fizz_end   |
| func  | 0x401140 | 0x401193 | 83   | fizz_buzz  |

```sh
perf benchmark fizz_c.o:fizz_buzz -n c -m throughput \
  -e cycles,instructions --data.arg0='[1,3,5,15]' --json > fizz_c.json
perf view -g 'data.rdi' \
  -e 'cycles/operations,instructions/operations,instructions/cycles' \
  --stat min,median,p90 -- fizz_c.json
```

| data.rdi      | stat   | cycles/operations | instructions/operations | instructions/cycles |
| :------------ | :----- | :---------------- | :---------------------- | :------------------ |
| [1, 3, 5, 15] | min    | 2.01              | 11.38                   | 2.71                |
| [1, 3, 5, 15] | median | 2.95              | 11.61                   | 4.10                |
| [1, 3, 5, 15] | p90    | 3.94              | 11.66                   | 5.62                |

```py
c = perf.benchmark(
    "fizz_c.o:fizz_buzz",
    name="c",
    mode=["throughput"],
    event=["cycles", "instructions"],
    data={"rdi": [1, 3, 5, 15]},
)
```

### C++ free functions

Runnable examples: [`branch.cpp`](examples/x86_64/branch.cpp) (branch prediction and
branchless code), [`dispatch.cpp`](examples/x86_64/dispatch.cpp) (virtual, static, CRTP,
table, and `std::function` dispatch), and [`hot_path.cpp`](examples/x86_64/hot_path.cpp)
(labeled region profiled in a process).

```sh
g++ -O3 -I . -c -o fizz_cpp.o fizz_cpp.cpp
perf benchmark fizz_cpp.o:fizz --list
```

| kind  | begin    | end      | size | name       |
| :---- | :------- | :------- | :--- | :--------- |
| label | 0x401154 | 0x401154 |      | fizz_begin |
| label | 0x401182 | 0x401182 |      | fizz_end   |
| func  | 0x401150 | 0x4011a3 | 83   | fizz_buzz  |

```sh
perf benchmark fizz_cpp.o:fizz_buzz -n cpp -m throughput \
  -e cycles,instructions --data.arg0='[1,3,5,15]' --json > fizz_cpp.json
perf view -g 'data.rdi' \
  -e 'cycles/operations,instructions/operations,instructions/cycles' \
  --stat min,median,p90 -- fizz_cpp.json
```

| data.rdi      | stat   | cycles/operations | instructions/operations | instructions/cycles |
| :------------ | :----- | :---------------- | :---------------------- | :------------------ |
| [1, 3, 5, 15] | min    | 2.00              | 11.41                   | 2.74                |
| [1, 3, 5, 15] | median | 2.97              | 11.63                   | 4.14                |
| [1, 3, 5, 15] | p90    | 3.96              | 11.68                   | 5.67                |

`--data.arg0='[1,3,5,15]'` pins the input register to four values. With no
`--data`, symbolic exploration finds inputs that reach each branch; a list
samples them per iteration according to the branch setting (exploration uses
the first list value). A scalar such as `--data.rdi=1` concretizes the register
during exploration and limits the solution space to that value. Exploration
budgets come from
`src/perf/cfg.ini` `backend.explore.*` (`steps`, `states`, `branches`, and
`time_budget` are unlimited at `0`; `time_budget` is in seconds otherwise) and
can be overridden with `--config.backend.explore.*`.

```py
cpp = perf.benchmark(
    "fizz_cpp.o:fizz_buzz",
    name="cpp",
    mode=["throughput"],
    event=["cycles", "instructions"],
    data={"rdi": [1, 3, 5, 15]},
)
```

### Rust free functions

Runnable examples: [`algorithm.rs`](examples/x86_64/algorithm.rs) (ILP, maps, sorting),
[`layout.rs`](examples/x86_64/layout.rs) (code layout), [`spinlock.rs`](examples/x86_64/spinlock.rs)
(contention and false sharing), and [`topdown.rs`](examples/x86_64/topdown.rs) (top-down
slots).

```sh
rustc --edition=2021 -C opt-level=3 --crate-type=lib --emit=obj -o fizz_rust.o fizz_rs.rs
perf benchmark fizz_rust.o:fizz_buzz -n rust -m throughput \
  -e cycles,instructions --data.arg0='[1,3,5,15]' --json > fizz_rust.json
perf view -g 'data.rdi' \
  -e 'cycles/operations,instructions/operations,instructions/cycles' \
  --stat min,median,p90 -- fizz_rust.json
```

| data.rdi      | stat   | cycles/operations | instructions/operations | instructions/cycles |
| :------------ | :----- | :---------------- | :---------------------- | :------------------ |
| [1, 3, 5, 15] | min    | 2.02              | 10.27                   | 2.10                |
| [1, 3, 5, 15] | median | 3.46              | 10.50                   | 3.11                |
| [1, 3, 5, 15] | p90    | 4.71              | 10.56                   | 4.18                |

```py
rust = perf.benchmark(
    "fizz_rust.o:fizz_buzz",
    name="rust",
    mode=["throughput"],
    event=["cycles", "instructions"],
    data={"rdi": [1, 3, 5, 15]},
)
```

> [!WARNING]
> Rust/LLVM may clone a labeled block. `perf benchmark fizz_rust.o --list` then
> prints `fizz_end` several times and warns that a region spans to its last
> copy. Target the function, or disable the transformation, rather than
> assuming one label pair is one region. C and C++ targets in this tutorial
> do not clone.

### Zig exported functions

```sh
zig build-obj -O ReleaseFast -femit-bin=fizz_zig.o fizz_zig.zig
perf benchmark fizz_zig.o:fizz_buzz -n zig -m throughput \
  -e cycles,instructions --data.arg0='[1,3,5,15]' --json > fizz_zig.json
perf view -g 'data.rdi' -e 'cycles/operations,instructions/operations' \
  --stat min,median,p90 -- fizz_zig.json
```

```py
zig = perf.benchmark(
    "fizz_zig.o:fizz_buzz",
    name="zig",
    mode=["throughput"],
    event=["cycles", "instructions"],
    data={"rdi": [1, 3, 5, 15]},
)
```

Compare all four compiled languages at once. This is a language shootout on
identical logic, not on different algorithms:

```sh
perf compare --baseline c -e cycles/operations -- \
  fizz_c.json fizz_cpp.json fizz_rust.json fizz_zig.json
```

| baseline | challenger | mode       | event             | data.rdi      | ci_low  | ci_high | p_value  | alpha | diff    |
| :------- | :--------- | :--------- | :---------------- | :------------ | :------ | :------ | :------- | :---- | :------ |
| c-xxx    | cpp-yyy    | throughput | cycles/operations | [1, 3, 5, 15] | -2.10%  | +2.40%  | 0.62e+00 | 0.05  | -       |
| c-xxx    | rust-zzz   | throughput | cycles/operations | [1, 3, 5, 15] | +16.73% | +23.46% | 2.02e-40 | 0.05  | +20.17% |
| c-xxx    | zig-www    | throughput | cycles/operations | [1, 3, 5, 15] | +3.10%  | +6.20%  | 1.10e-06 | 0.05  | +4.60%  |

A non-significant row shows `-`, not zero. Read `p_value`/`p_adjusted` and the
confidence interval, not the medians; the Python frame also exposes
`significant`. Current CLI tables also print `p_adjusted`, `n_a`, `n_b`, and
`n_required`; the transcripts here omit those columns (and sometimes the
`config.*` columns) to keep them readable.

### Heap-backed sorting with pointer-and-length interfaces

The sort functions take `(pointer, length)`. With only the length passed, the
harness creates a heap buffer with random contents. Nothing is embedded in the
source. Explicit contents can still be passed per address when needed.
[`algorithm.rs`](examples/x86_64/algorithm.rs) compares `sort_unstable` with `sort_stable`
on heap-backed data.

```sh
g++ -O3 -I . -c -o sort_cpp.o sort_cpp.cpp
rustc --edition=2021 -C opt-level=3 --crate-type=lib --emit=obj -o sort_rust.o sort_rs.rs

perf benchmark sort_cpp.o:sort_bench -n cpp-sort -m throughput \
  -e cycles,instructions --data.rsi=16 --json > sort_cpp.json
perf benchmark sort_rust.o:sort_bench -n rust-sort -m throughput \
  -e cycles,instructions --data.rsi=16 --json > sort_rust.json

perf view -g 'data.rsi' -e 'cycles/operations,instructions/operations' \
  --stat min,median,p90 -- sort_cpp.json
perf view -g 'data.rsi' -e 'cycles/operations,instructions/operations' \
  --stat min,median,p90 -- sort_rust.json
```

C++ insertion sort, n = 16, random heap buffer:

| data.rsi | stat   | cycles/operations | instructions/operations |
| :------- | :----- | :---------------- | :---------------------- |
| 16.00    | min    | 9.40              | 38.10                   |
| 16.00    | median | 10.20             | 38.40                   |
| 16.00    | p90    | 11.80             | 38.90                   |

Rust insertion sort, n = 16, random heap buffer:

| data.rsi | stat   | cycles/operations | instructions/operations |
| :------- | :----- | :---------------- | :---------------------- |
| 16.00    | min    | 3.10              | 19.20                   |
| 16.00    | median | 3.45              | 19.60                   |
| 16.00    | p90    | 3.90              | 19.90                   |

The two implementations share the algorithm, so the delta is codegen, not
algorithm choice. Vary the length to study scaling:

```sh
perf benchmark sort_cpp.o:sort_bench -n cpp-sort -m throughput \
  -e cycles,instructions --data.rsi='[4,8,16,32]' --json > sort_scale.json
perf view -e 'cycles/operations' -g 'data.rsi' --stat min,median,p90 -- sort_scale.json
perf plot --config.backend=ascii --config.figure.figsize='[6,4]' \
  -e 'cycles/operations' -t point -x data.rsi -- sort_scale.json
```

```sh
perf compare --baseline cpp-sort -e cycles/operations,instructions/operations -- \
  sort_cpp.json sort_rust.json
```

| baseline          | challenger         | mode       | event                   | data.rsi | ci_low  | ci_high | p_value  | alpha | diff    |
| :---------------- | :----------------- | :--------- | :---------------------- | :------- | :------ | :------ | :------- | :---- | :------ |
| cpp-sort-2705f1ec | rust-sort-b8aa4818 | throughput | cycles/operations       | 16       | -66.20% | -63.40% | 0.00e+00 | 0.05  | -64.80% |
| cpp-sort-2705f1ec | rust-sort-b8aa4818 | throughput | instructions/operations | 16       | -49.10% | -48.80% | 0.00e+00 | 0.05  | -48.90% |

```py
import pandas as pd

cpp = perf.benchmark(
    "sort_cpp.o:sort_bench",
    name="cpp-sort",
    mode=["throughput"],
    event=["cycles", "instructions"],
    data={"rsi": 16},
)
rust = perf.benchmark(
    "sort_rust.o:sort_bench",
    name="rust-sort",
    mode=["throughput"],
    event=["cycles", "instructions"],
    data={"rsi": 16},
)
print(perf.compare(pd.concat([cpp, rust]), baseline="cpp-sort"))
```

To pass explicit contents for a small deterministic case, add explicit words:

```sh
perf benchmark sort_cpp.o:sort_bench -m throughput -e cycles \
  --data.rdi=0x42000000000 --data.rsi=4 \
  '--data[0x42000000000]=9' '--data[0x42000000008]=1' \
  '--data[0x42000000010]=7' '--data[0x42000000018]=3'
```

### Member-like functions with an explicit object

A member-like function takes `this` in `rdi` and `n` in `rsi`. Put the object
at a harness-owned address and write its fields as words:

```sh
perf benchmark counter.o:member --list
```

| kind  | begin    | end      | size | name                           |
| :---- | :------- | :------- | :--- | :----------------------------- |
| label | 0x401144 | 0x401144 |      | member_begin                   |
| label | 0x40117f | 0x40117f |      | member_end                     |
| func  | 0x401140 | 0x40118c | 76   | counter_member(Counter*, long) |

```sh
perf benchmark 'counter.o:counter_member(Counter*, long)' -m latency -e cycles \
  --data.rdi=0x42000000000 --data.rsi=100 \
  '--data[0x42000000000]=1' '--data[0x42000000008]=3' |
  perf view -g 'data.*' -e 'cycles/operations' --stat min,median,p90
```

| data.0x42000000000 | data.0x42000000008 | data.rdi         | data.rsi | stat   | cycles/operations |
| :----------------- | :----------------- | :--------------- | :------- | :----- | :---------------- |
| 1.00               | 3.00               | 4535485464576.00 | 100.00   | min    | 101.00            |
| 1.00               | 3.00               | 4535485464576.00 | 100.00   | median | 128.00            |
| 1.00               | 3.00               | 4535485464576.00 | 100.00   | p90    | 398.00            |

`--data[ADDR]=VALUE` writes one word. The two `long` fields are at `+0` and
`+8`. The `this` pointer is `0x42000000000`; `rdi` shows it in decimal in the
frame. If a target needs state the harness cannot own, wrap the interesting part
in `PERF_LABEL` and target that region. For setup/teardown on stateful tables,
see the hash example next.

```py
member = perf.benchmark(
    "counter.o:counter_member(Counter*, long)",
    mode=["latency"],
    event=["cycles"],
    data={
        "rdi": 0x42000000000,
        "rsi": 100,
        "0x42000000000": 1,
        "0x42000000008": 3,
    },
)
```

### Hash-map lookups with setup

[`algorithm.rs`](examples/x86_64/algorithm.rs) benchmarks Rust `HashMap` against
`BTreeMap` and hashes strings from explicit `--data[ADDR:]=` contents.

```sh
perf benchmark hash_cpp.o:hash_ --list
perf benchmark hash_cpp.o:hash_lookup -n cpp-hash -m latency -e cycles \
  --setup 'hash_cpp.o:hash_setup()' --data.arg0=42 --json > hash_cpp.json
perf view -g 'data.rdi' -e 'cycles/operations' --stat min,median,p90 -- hash_cpp.json
```

| data.rdi | stat   | cycles/operations |
| :------- | :----- | :---------------- |
| 42.00    | min    | 25.00             |
| 42.00    | median | 26.00             |
| 42.00    | p90    | 35.00             |

Rust `HashMap` as a shared library (the cdylib includes the standard library):

```sh
rustc --edition=2021 -C opt-level=3 --crate-type=cdylib -o libhash_rust.so hash_rs.rs
perf benchmark ./libhash_rust.so:hash_lookup -n rust-hash -m latency \
  -e cycles --data.arg0=42 --json > hash_rust.json
perf view -g 'data.rdi' -e 'cycles/operations' --stat min,median,p90 -- hash_rust.json
```

| data.rdi | stat   | cycles/operations |
| :------- | :----- | :---------------- |
| 42.00    | min    | 46.00             |
| 42.00    | median | 47.00             |
| 42.00    | p90    | 50.00             |

```sh
perf compare --baseline cpp-hash -e cycles/operations -- hash_cpp.json hash_rust.json
```

| baseline          | challenger         | mode    | event             | data.rdi | ci_low  | ci_high | p_value  | alpha | diff    |
| :---------------- | :----------------- | :------ | :---------------- | :------- | :------ | :------ | :------- | :---- | :------ |
| cpp-hash-f39cad93 | rust-hash-d6f63826 | latency | cycles/operations | 42       | +79.63% | +81.54% | 0.00e+00 | 0.05  | +81.05% |

The C++ default hasher and Rust's default SipHash are different, and the lookup
runs through different standard libraries. The number answers “what does this
lookup cost here?”, not “which language hashes faster”.

```py
hash_cpp = perf.benchmark(
    "hash_cpp.o:hash_lookup",
    name="cpp-hash",
    mode=["latency"],
    event=["cycles"],
    setup="hash_setup()",
    data={"rdi": 42},
)
hash_rust = perf.benchmark(
    "./libhash_rust.so:hash_lookup",
    name="rust-hash",
    mode=["latency"],
    event=["cycles"],
    data={"rdi": 42},
)
```

### Native Linux programs: `main` with arguments

`perf benchmark FILE:main -m latency --argv args…` lays out `argc`, `argv`, `envp`,
and the auxiliary vector exactly as `__libc_start_main` does. Use `--argv`
(repeatable) for program arguments and `--env KEY=VALUE` for environment.

```sh
mkdir -p tree-data
perf benchmark /usr/bin/tree:main -m latency --argv tree-data |
  perf view -e 'duration_time/operations' -g 'file,name,mode,data.rdi' \
    --stat min,median,p90,p99
```

| file          | name | mode    | data.rdi | stat   | duration_time/operations |
| :------------ | :--- | :------ | :------- | :----- | :----------------------- |
| tree@b3c9c390 | main | latency | 2.00     | min    | 5.66us                   |
| tree@b3c9c390 | main | latency | 2.00     | median | 9.19us                   |
| tree@b3c9c390 | main | latency | 2.00     | p90    | 9.50us                   |
| tree@b3c9c390 | main | latency | 2.00     | p99    | 10.05us                  |

Environment:

```sh
perf benchmark /usr/bin/tree:main -m latency \
  --env LANG=C.UTF-8 --argv tree-data --argv --help
```

```py
df = perf.benchmark(
    target="/usr/bin/tree:main",
    mode=["latency"],
    event=["duration_time"],
    argv=["/usr/bin/tree", "tree-data", "--help"],
    env=["LANG=C.UTF-8"],
)
print(df["duration_time"].median())
```

> [!NOTE]
> With `--argv`, `--data.rdi`, `--data.rsi`, `--data.rdx` (and `arg0`–`arg2`) are
> refused because the process ABI owns them. Other `--data` keys still apply.
> Entry points receive synthesized `argv`/`envp` from `--argv`/`--env`.
> [`hot_path.cpp`](examples/x86_64/hot_path.cpp) is a runnable `main` with a marked hot
> region.

### Runnable x86-64 examples

The [`examples/x86_64/`](examples/x86_64/) directory holds self-contained C, C++, Rust, and
assembly files with runnable `RUN:` commands. Each file is a `lit` test and is
linked from the matching section below; see [`examples/README.md`](examples/README.md) for how to
run one or all of them.

| Example                                                        | Language | Demonstrates                                                                 |
| -------------------------------------------------------------- | -------- | ---------------------------------------------------------------------------- |
| [`examples/x86_64/algorithm.rs`](examples/x86_64/algorithm.rs) | Rust     | dependency chains, threads, `HashMap` vs `BTreeMap`, sorting, string hashing |
| [`examples/x86_64/aliasing.c`](examples/x86_64/aliasing.c)     | C        | 4 KiB store/load aliasing (4092 vs 4160 byte offsets)                        |
| [`examples/x86_64/alignment.c`](examples/x86_64/alignment.c)   | C        | alignment attributes, profile → `perf optimize`, equivalence proof           |
| [`examples/x86_64/branch.cpp`](examples/x86_64/branch.cpp)     | C++      | predictable vs unpredictable branches vs branchless, `compare`, `analyze`    |
| [`examples/x86_64/dispatch.cpp`](examples/x86_64/dispatch.cpp) | C++      | virtual, template/static, CRTP, function-table, and `std::function` dispatch |
| [`examples/x86_64/hot_path.cpp`](examples/x86_64/hot_path.cpp) | C++      | one `PERF_LABEL` region profiled in a process vs benchmarked in isolation    |
| [`examples/x86_64/inline.c`](examples/x86_64/inline.c)         | C        | `noinline` vs inlined helper in a hot loop                                   |
| [`examples/x86_64/layout.rs`](examples/x86_64/layout.rs)       | Rust     | `--func.align`, `--func.order`, `--icache`, code layout                      |
| [`examples/x86_64/linalg.c`](examples/x86_64/linalg.c)         | C        | scalar/SIMD dot product, matmul loop order, OpenMP scaling                   |
| [`examples/x86_64/memory.c`](examples/x86_64/memory.c)         | C        | cache-tier sweep, AoS vs SoA, cache-set conflicts, DWARF field analysis      |
| [`examples/x86_64/prefetch.c`](examples/x86_64/prefetch.c)     | C        | software prefetch in a dependent pointer chase                               |
| [`examples/x86_64/spec.s`](examples/x86_64/spec.s)             | asm      | CPU-op snippets, latency/throughput models, `@core`, `--code.align` sweep    |
| [`examples/x86_64/spinlock.rs`](examples/x86_64/spinlock.rs)   | Rust     | atomic/spinlock contention, padded vs packed false sharing                   |
| [`examples/x86_64/topdown.rs`](examples/x86_64/topdown.rs)     | Rust     | all four L1 top-down slots                                                   |

## Controlled experiments

A benchmark is reproducible only when the state is. Start with this rule: change
one axis, hold everything else, and record the config with the artifact.
Runnable sweeps: [`memory.c`](examples/x86_64/memory.c) (cache tiers, AoS/SoA, conflicts),
[`branch.cpp`](examples/x86_64/branch.cpp) (branch prediction), [`aliasing.c`](examples/x86_64/aliasing.c)
(4 KiB aliasing), and [`prefetch.c`](examples/x86_64/prefetch.c) (software prefetch).

| Axis               | CLI                                                               | What it answers                      |
| ------------------ | ----------------------------------------------------------------- | ------------------------------------ |
| input registers    | `--data.arg0=15`, `--data.arg0='[1,3,5]'`                         | does the input change the cost?      |
| input memory       | `--data[0x42000000000]=123`, `--data[0x42000000000:]=bytes`       | does this address/value matter?      |
| data cache         | `--config.dcache=hot,warm,cool,cold`                              | L1/L2/L3/DRAM residency              |
| data TLB           | `--config.dtlb=hot,cold`                                          | page-walk cost                       |
| instruction cache  | `--config.icache=hot,cold`                                        | code footprint                       |
| instruction TLB    | `--config.itlb=hot,cold`                                          | code translation                     |
| branch prediction  | `--config.branch=predictable,unpredictable`                       | misprediction cost                   |
| alignment / layout | `--config.code.align=1,16`, `--config.func.align=16`              | front-end fetch/layout               |
| backend            | `--backend loop`, `--backend unroll`                              | loop overhead vs unroll differential |
| sample size        | `--config.backend.samples=100`, `--config.backend.iterations=100` | noise floor and trip count           |
| placement          | `--config.thread.affinity=0`, `--config.thread.numa=0`            | which CPU/core/node                  |
| seed               | `--config.backend.seed=123`                                       | deterministic input sampling         |

Without an explicit `--config.backend.iterations`, the trip count auto-calibrates
over the `backend.iterations` window from `src/perf/cfg.ini` toward
`backend.<name>.target`; `samples` also defaults from `src/perf/cfg.ini` (latency
reports one row per trip and ignores it).

Config overrides accept the shorter `--KEY=VALUE` form when `KEY` is not already a
native option: `--dtlb=hot` is `--config.dtlb=hot`, and `--dcache.L1=hit_rate:100`
is `--config.dcache.L1=hit_rate:100`. Native options win: `perf benchmark --mode`
is the benchmark mode; `mode` is analyze-only.

Basic uses:

```sh
perf benchmark fizz_cpp.o:fizz_buzz --data.arg0='[1,3,5]'
perf benchmark 'mov rax, [rdi]' --config.dcache=hot,cold
perf benchmark 'branch.s:branchy..branchy_end' --config.branch=predictable,unpredictable
perf benchmark 'mov eax, 42' --config.code.align=1,16
perf benchmark fizz_cpp.o:fizz_buzz --config.thread.affinity=0
```

For a controlled A/B, pin the state that is not the variable:

```sh
PIN=(
  --config.backend=loop
  --config.backend.loop.runs=10
  --config.branch=predictable
  --config.dcache=hot
  --config.dtlb=hot
  --config.icache=hot
  --config.itlb=hot
  --config.func.align=16
  --config.func.order=original
  --config.thread.affinity=0
)

perf benchmark fizz_cpp.o:fizz_buzz -m latency -e cycles,instructions "${PIN[@]}"
```

```py
PIN = {
    "backend": {"loop": {"runs": 10}},
    "branch": "predictable",
    "dcache": "hot",
    "dtlb": "hot",
    "icache": "hot",
    "itlb": "hot",
    "func": {"align": 16, "order": "original"},
    "thread": {"affinity": 0},
}

df = perf.benchmark(
    "fizz_cpp.o:fizz_buzz",
    mode=["latency"],
    event=["cycles", "instructions"],
    config=PIN,
)
```

> [!IMPORTANT]
> The default `[benchmark]` config in `src/perf/cfg.ini` sweeps the cache/TLB,
> branch, and alignment axes unless the target cannot observe them. Pin the
> tiers you are not studying. Do not sweep two axes and read the corner. See
> [config](src/README.md#config).

> [!CAUTION]
> Cache configuration does not change the backend; `loop` is used for every
> combination. Use `--backend unroll` explicitly only when you intentionally
> want the differential measurement.

Config sweeps are observations, not A/B verdicts. Use `perf view` grouped by
the swept axis for them; use `perf compare` for different binaries:

```sh
perf benchmark 'mov rax, [rdi]' -m latency -e cycles \
  --data.rdi=0x42000000000 '--data[0x42000000000]=123' \
  --config.dcache=hot,cold --json > cache.json
perf view -e 'cycles/operations' -g 'config.dcache' --stat min,median,p90 -- cache.json
```

## Live-process profiling

Benchmarking isolates code; profiling observes the real control flow. `perf
profile` patches selected addresses with `rdpmc`/`rdtsc` detours, records a ring
buffer, and never recompiles or single-steps. [`hot_path.cpp`](examples/x86_64/hot_path.cpp)
profiles and benchmarks one `PERF_LABEL` region, and
[`alignment.c`](examples/x86_64/alignment.c) feeds a profiled hot function into
`perf optimize`.

```sh
perf profile --list -- ./work 10 20
```

| kind  | begin    | end      | size | name       |
| :---- | :------- | :------- | :--- | :--------- |
| label | 0x401164 | 0x401164 |      | work_begin |
| label | 0x40117c | 0x40117c |      | work_end   |
| func  | 0x401160 | 0x401184 | 36   | work       |

```sh
perf profile -f work -e cycles --json --output profile_work.json -- ./work 100 1000
perf view -e 'name,mode,cycles/operations' -g 'name,mode' \
  --stat min,median,p90,p99 -- profile_work.json
```

| name | mode   | stat   | cycles/operations |
| :--- | :----- | :----- | :---------------- |
| work | record | min    | 2959.00           |
| work | record | median | 2975.00           |
| work | record | p90    | 2977.00           |
| work | record | p99    | 2978.00           |

A region target records one begin/end interval instead of function entry/exit:

```sh
perf profile -f work_begin..work_end -e cycles \
  --json --output profile_region.json -- ./work 100 1000
perf view -e 'name,mode,cycles/operations' -g 'name,mode' \
  --stat min,median,p90 -- profile_region.json
```

| name                 | mode   | stat   | cycles/operations |
| :------------------- | :----- | :----- | :---------------- |
| work_begin..work_end | record | min    | 3012.00           |
| work_begin..work_end | record | median | 3014.00           |
| work_begin..work_end | record | p90    | 3016.00           |

The label region is slightly more expensive than the function because it
includes loop entry/exit; that is expected, not noise.

Track several points at once and change the ring size when the hit rate is high:

```sh
perf profile -f work -f work_begin..work_end -e cycles,branch-misses \
  --buffer-size 65536 --json --output profile_multi.json -- ./work 100 1000
perf view -- profile_multi.json
perf view -e 'name,cycles/operations' -g 'name' --stat min,median -- profile_multi.json
```

```py
df = perf.profile(cmd=["./work", "100", "1000"], event=["cycles"], filter=["work"])
print(df["cycles"].median())

region = perf.profile(
    cmd=["./work", "100", "1000"],
    event=["cycles"],
    filter=["work_begin..work_end"],
)
```

- Track-target, event, and ring-buffer defaults come from `src/perf/cfg.ini`
  `[profile]` (`filter`, `event`, `buffer-size`); pass `-f`, `-e`, or
  `--buffer-size` to override. The shipped event is `duration_time` (`rdtsc`,
  reported in ns); `-e cycles` uses core cycles and requires user-space `rdpmc`.
- A function filter patches entry and intercepts returns through a shadow
  stack; a label/region filter uses a trampoline.
- `--buffer-size N` rounds the ring to a power of two.
- Every hit carries its thread id (`tid`); `perf view` can group by `tid`, and
  `cycles/operations/threads` normalizes concurrent work.
- Use `perf benchmark` for an isolated cost and `perf profile` for a real
  process. They answer different questions.

Workflow: profile to find the hot function, then benchmark it in isolation:

```sh
perf profile -f work -e cycles --json --output profile_work.json -- ./work 100 1000
perf benchmark work.o:work -m throughput -e cycles --data.rdi=1000 --json > work_iso.json
perf view -e 'cycles/operations' --stat min,median -- profile_work.json work_iso.json
```

See [`perf profile`](bin/README.md#perf-profile) and
[live profiling internals](src/README.md#profile).
For complementary ways to observe execution, see [Cycle-by-cycle
Micro-architectural Introspection](https://gamozolabs.github.io/metrology/2019/08/19/sushi_roll.html)
and GDB's [Recording and Replaying Execution](https://sourceware.org/gdb/current/onlinedocs/gdb.html/Process-Record-and-Replay.html).

## Instruction analysis

`perf analyze` does not benchmark or measure the target natively. It
disassembles every instruction, explores input states, and joins measured
counters by IP when you provide data. Runnable examples:
[`spec.s`](examples/x86_64/spec.s) (instruction latency/throughput),
[`memory.c`](examples/x86_64/memory.c) (DWARF field columns), and
[`prefetch.c`](examples/x86_64/prefetch.c) (pointer-chase prefetch loop). It accepts the same
`--data`/`--setup`/`--teardown`/`--config` forms as `perf benchmark`.
Shared-library symbols and glibc indirect functions resolve to the loaded
implementation. For a shared-library call target without explicit `--data`,
analyze may probe generic zero/pointer argument candidates (up to 16 on x86-64,
one short-lived forked child per candidate) until one returns without faulting,
solely to select safe inputs for symbolic exploration. Only that return/fault
status picks the candidate; its return value, timing, and counters are not used
or reported. Snippets, executables/objects, explicit-data targets, and
`disassemble`/`trace` modes never run the target.
`--config.mode` defaults from `src/perf/cfg.ini` (`auto` in the shipped file);
`disassemble` lists target bytes only,
`trace` follows jumps and direct calls, and `explore` traces control flow then
performs symbolic exploration. `auto` keeps exploration when the target has
calls, branches, memory access, setup/teardown, or a faulting instruction, and
otherwise skips it for straight-line register-only code.

```sh
perf analyze fizz_cpp.o:fizz_buzz \
  -e index,address,size,latency,throughput,uops,ports,assembly-intel --data.arg0=15
perf analyze 'mov eax, 42; add eax, 0x8888888; ret'
perf analyze fizz.s:fizz_buzz..fizz_end
```

| index | address   | encoding       | size | latency | throughput | uops | ports        | assembly-intel     |
| :---- | :-------- | :------------- | :--- | :------ | :--------- | :--- | :----------- | :----------------- |
| 0     | 0x1000000 | b8 2a 00 00 00 | 5    |         | 0.20       | 1.00 | 1*p0156B      | mov eax, 0x2a      |
| 1     | 0x1000005 | 05 88 88 88 08 | 5    | 1.00    | 0.20       | 1.00 | 1*p0156B      | add eax, 0x8888888 |
| 2     | 0x100000a | c3             | 1    |         | 2.25       | 2.00 | 1*p06+1*p23A   | ret                |

`latency`, `throughput`, `uops`, and `ports` come from
[uops.info](https://uops.info) for the detected microarchitecture, not
counter readings. Set `--config.arch=SKX` (or another uops.info architecture such
as `ADL-P` or `ZEN4`) to model a different target; brand aliases such as
`haswell` or `alderlake` also work, and `native` selects the host. The
XML is downloaded and cached on first use. Blank means the model has no entry or
the XML is unavailable. The measured columns only appear when a counter source is
joined.

The instruction encodings and semantics behind the listing are documented in the
[Intel Software Developer's Manual](https://www.intel.com/content/www/us/en/developer/articles/technical/intel-sdm.html)
and the [Intel Instruction Reference](https://intel.github.io/SDM/sdm.html); the
[Intel Intrinsics Guide](https://www.intel.com/content/www/us/en/docs/intrinsics-guide/index.html)
maps intrinsics to the same instructions.

State and source. `source` uses DWARF when available (see
[ABI, DWARF, ELF](https://refspecs.linuxbase.org)), otherwise the decompiler
with the detected language. Use `source-debug` to force DWARF, or
`source-decompile-c`, `source-decompile-go`, and `source-decompile-rust` to
force a decompiler language; the decompiler can emit Rust pseudocode for a C++
binary:

```sh
perf analyze fizz_cpp.o:fizz_buzz -e index,assembly-intel,source-decompile-rust \
  --data.arg0=15
```

| index | assembly-intel            | source-decompile-rust                        |
| :---- | :------------------------ | :------------------------------------------- |
| 0     | endbr64                   | if a0 * 4008636143 + 143165576 > 286331152 { |
| 1     | imul eax, edi, 0xeeeeeeef |                                              |
| 2     | mov edx, 3                | v1 = 3;                                      |
| 3     | add eax, 0x8888888        | if a0 * 4008636143 + 143165576 > 286331152 { |
| ...   |                           |                                              |
| 12    | ret                       | return v1;                                   |

A source event is a column, for example `-e index,assembly-intel,source-decompile-rust`.
Repeated `-e` flags are combined, and multiple source events can be combined in
one analysis, each becoming its own column
(e.g. `-e source,source-decompile-rust,source-decompile-go`).

Struct fields. With DWARF present, `field-name`, `field-offset`, and `field-size`
name the field a memory operand touches, including nested structs and arrays:

```sh
perf analyze a.out:global_price -e index,assembly-intel,field-name,field-offset,field-size
```

| index | assembly-intel                       | field-name         | field-offset | field-size |
| :---- | :----------------------------------- | :----------------- | :----------- | :--------- |
| 1     | movsd xmm0, qword ptr [rip + 0x2eac] | record.value       | 8            | 8          |
| 2     | addsd xmm0, qword ptr [rip + 0x2eb4] | record.pair.second | 32           | 8          |

Columns stay blank without DWARF or when the operand cannot be tied to a field;
columns that are empty for every row are hidden from the table (but stay in the
DataFrame and `--json`).

Use `-e assembly-intel` or `-e assembly-att` for the disassembly; `-e depth`
adds the branch nesting level (`0`, `1`, `2`, ...). A lone assembly column is
displayed with an `.intel_syntax` or `.att_syntax` header, so it is a valid
assembler script:

```sh
perf analyze fizz_cpp.o:fizz_buzz -e assembly-intel --data.arg0=15
perf analyze fizz_cpp.o:fizz_buzz -e index,depth,assembly-intel --data.arg0=15
```

Filter the instruction list with `perf view`:

```sh
perf analyze fizz_cpp.o:fizz_buzz --data.arg0=15 \
  -e index,file,name,address,encoding,size,latency,throughput,assembly-intel,data.rdi \
  | perf view --filter 'latency > 0.5'
```

| index | file                | name      | address  | encoding       | size | latency | throughput | assembly-intel     | data.rdi |
| :---- | :------------------ | :-------- | :------- | :------------- | :--- | :------ | :--------- | :----------------- | :------- |
| 2     | fizz_cpp.o@31e39c2a | fizz_buzz | 0x40115a | ba 03 00 00 00 | 5    | 1.00    | 0.20       | mov edx, 3         | [15]     |
| 3     | fizz_cpp.o@31e39c2a | fizz_buzz | 0x40115f | 05 88 88 88 08 | 5    | 1.00    | 0.20       | add eax, 0x8888888 | [15]     |
| ...   |                     |           |          |                |      |         |            |                    |          |

`data.*` cells are lists, so test membership (pipe `--json` so the list cells
stay lists):

```sh
perf analyze fizz_cpp.o:fizz_buzz --json | perf view --filter '15 in `data.rdi`'
```

AT&T syntax variant:

```sh
perf analyze fizz_cpp.o:fizz_buzz -e index,assembly-att --data.arg0=15
```

Machine-code handoff. `-e assembly-intel` (or `assembly-att`) makes the table a
valid [llvm-mca](https://llvm.org/docs/CommandGuide/llvm-mca.html) script. The
model is static: it does not include cache misses or branch mispredictions:

```sh
perf analyze fizz_cpp.o:fizz_buzz -e assembly-intel --data.arg0=15 |
  llvm-mca -mcpu=alderlake -iterations=1
```

Join [Linux `perf`](https://perfwiki.github.io/main/) samples:

```sh
perf record -e cycles:u -c 100000 -o perf.data -- ./work 100 1000
perf analyze work:work -e index,address,size,assembly-intel,cycles \
  --data.arg0=1000 -- perf.data
```

cannot map 2 sample(s) onto the target; they are left out of the joined counters

| index | address  | size | assembly-intel | cycles    |
| :---- | :------- | :--- | :------------- | :-------- |
| 0     | 0x401160 | 4    | endbr64        |           |
| 1     | 0x401164 | 2    | test edi, edi  |           |
| ...   |          |      |                |           |
| 7     | 0x401173 | 2    | add eax, edx   | 200000.00 |
| 8     | 0x401175 | 3    | add edx, 1     | 300000.00 |
| 9     | 0x401178 | 2    | cmp edi, edx   | 300000.00 |
| 10    | 0x40117a | 2    | jne .L401170   |           |

The warning is useful: samples outside the target are left out rather than
silently attributed. These `cycles` values are joined sample weights, not a
normalized cycle count. For whole-program triage with linux-perf (`perf stat`,
`top`, `record`, `report`, `annotate`, `mem`, `probe`, `list`, `script`) and
more `perf.data` handling, see [skills/perf/perf-stat/SKILL.md](skills/perf/perf-stat/SKILL.md),
[skills/perf/perf-record/SKILL.md](skills/perf/perf-record/SKILL.md),
[skills/perf/perf-report/SKILL.md](skills/perf/perf-report/SKILL.md),
[skills/perf/perf-annotate/SKILL.md](skills/perf/perf-annotate/SKILL.md), and
[skills/perf/perf-analyze/SKILL.md](skills/perf/perf-analyze/SKILL.md). The same join works with
perf-labs envelopes:

```sh
perf analyze work.o:work -- work_iso.json
perf analyze work.o:work -- profile_work.json
perf analyze fizz_cpp.o:fizz_buzz --data.arg0=15 \
  -e assembly-intel,latency,throughput --json > analyze.json
perf view -- analyze.json
perf view -e assembly-intel,latency -- analyze.json
perf analyze fizz_cpp.o:fizz_buzz --data.arg0=15 | perf view
```

`perf view` renders saved or piped analyze output as the analysis table; `-e`
selects columns or evaluates expressions over the analyzed rows, which keeps the
expensive analysis separate from how it is viewed.

```py
disasm = perf.analyze(
    "fizz_cpp.o:fizz_buzz",
    event=["index", "address", "size", "assembly-intel", "latency", "throughput"],
    data={"rdi": 15},
)
print(disasm.head())

with_source = perf.analyze(
    "fizz_cpp.o:fizz_buzz",
    event=["source-decompile-rust"],
)
```

> [!NOTE]
> `perf analyze` is a model plus a listing. It is not evidence that a counter
> moved. Use it to form a hypothesis, then measure the change.
> See [perf analyze](bin/README.md#perf-analyze).

## Comparing measurements: statistical significance

`perf compare` is the verdict tool: two-sided Welch t-tests on the arithmetic
mean and log scale, distribution-free permutation tests, and BCa bootstrap
intervals. Runnable comparisons live in [`algorithm.rs`](examples/x86_64/algorithm.rs),
[`linalg.c`](examples/x86_64/linalg.c), [`branch.cpp`](examples/x86_64/branch.cpp), and
[`spinlock.rs`](examples/x86_64/spinlock.rs). There is no fixed 30-sample rule; `n_required` reports the per-side
sample count needed for 80% power against the observed effect. Multiplicity is
corrected with the configured `correction` (`--correction holm|bh|none`; default
from `src/perf/cfg.ini`). Runs are matched on
`mode`, every `config.*` value, and every `data.*` value (`-g/--group-by`), not
on name or binary.

### Cross-language comparison: C, C++, Rust, and assembly

```sh
perf benchmark fizz_c.o:fizz_buzz -n c -m throughput \
  -e cycles,instructions --data.arg0='[1,3,5,15]' --json > cmp_c.json
perf benchmark fizz_cpp.o:fizz_buzz -n cpp -m throughput \
  -e cycles,instructions --data.arg0='[1,3,5,15]' --json > cmp_cpp.json
perf benchmark fizz_rust.o:fizz_buzz -n rust -m throughput \
  -e cycles,instructions --data.arg0='[1,3,5,15]' --json > cmp_rust.json
perf benchmark 'fizz.s:fizz_buzz..fizz_end' -n asm -m throughput \
  -e cycles,instructions --data.arg0='[1,3,5,15]' --json > cmp_asm.json

perf compare --baseline c -e cycles/operations,instructions/operations -- \
  cmp_c.json cmp_cpp.json cmp_rust.json cmp_asm.json
```

| baseline   | challenger    | mode       | event                   | data.rdi      | ci_low   | ci_high  | p_value  | alpha | diff     |
| :--------- | :------------ | :--------- | :---------------------- | :------------ | :------- | :------- | :------- | :---- | :------- |
| c-0c86c06f | cpp-1a2b3c4d  | throughput | cycles/operations       | [1, 3, 5, 15] | -3.10%   | +2.80%   | 6.20e-01 | 0.05  | -        |
| c-0c86c06f | rust-0daab4fa | throughput | cycles/operations       | [1, 3, 5, 15] | +16.73%  | +23.46%  | 2.02e-40 | 0.05  | +20.17%  |
| c-0c86c06f | asm-d1509b55  | throughput | cycles/operations       | [1, 3, 5, 15] | +586.90% | +629.75% | 0.00e+00 | 0.05  | +615.02% |
| c-0c86c06f | asm-d1509b55  | throughput | instructions/operations | [1, 3, 5, 15] | +82.73%  | +82.84%  | 0.00e+00 | 0.05  | +82.78%  |
| c-0c86c06f | rust-0daab4fa | throughput | instructions/operations | [1, 3, 5, 15] | -9.69%   | -9.60%   | 0.00e+00 | 0.05  | -9.65%   |

Reading the table:

- `diff` is signed percentage; negative is faster for cycles/time, positive is
  faster for IPC/throughput. A shown value implies significance.
- `ci_low`/`ci_high` are in the same percentage units. The CLI table hides
  `significant`; `diff` is shown only when `p_adjusted < alpha`. The Python
  frame keeps `significant` and `p_adjusted`.
- The asm version uses three `idiv`s; it executes more instructions and is much
  slower here. That is a property of these implementations.
- The Rust version is ~20% slower in cycles but ~9.6% fewer instructions.

The `-0c86c06f` suffix is a run id; compare strips exactly eight hex characters
when matching `cpp-<id>` to `cpp`. The next run has different ids.

### Same algorithm in C++ and Rust: `sort`

```sh
perf benchmark sort_cpp.o:sort_bench -n cpp-sort -m throughput \
  -e cycles,instructions --data.rsi=16 --json > sort_cpp.json
perf benchmark sort_rust.o:sort_bench -n rust-sort -m throughput \
  -e cycles,instructions --data.rsi=16 --json > sort_rust.json
perf compare --baseline cpp-sort -e cycles/operations,instructions/operations -- \
  sort_cpp.json sort_rust.json
```

| baseline          | challenger         | mode       | event                   | data.rsi | ci_low  | ci_high | p_value  | alpha | diff    |
| :---------------- | :----------------- | :--------- | :---------------------- | :------- | :------ | :------ | :------- | :---- | :------ |
| cpp-sort-2705f1ec | rust-sort-b8aa4818 | throughput | cycles/operations       | 16       | -66.10% | -63.20% | 0.00e+00 | 0.05  | -64.70% |
| cpp-sort-2705f1ec | rust-sort-b8aa4818 | throughput | instructions/operations | 16       | -49.20% | -48.70% | 0.00e+00 | 0.05  | -48.90% |

Because the algorithm is identical, this delta is codegen and inlining, not a
different sort. Change `--data.rsi` to study scaling; each length is matched
separately.

### Hash maps: same key, different standard libraries

```sh
perf compare --baseline cpp-hash -e cycles/operations -- hash_cpp.json hash_rust.json
```

| baseline          | challenger         | mode    | event             | data.rdi | ci_low  | ci_high | p_value  | alpha | diff    |
| :---------------- | :----------------- | :------ | :---------------- | :------- | :------ | :------ | :------- | :---- | :------ |
| cpp-hash-f39cad93 | rust-hash-d6f63826 | latency | cycles/operations | 42       | +79.63% | +81.54% | 0.00e+00 | 0.05  | +81.05% |

The C++ default hasher and Rust's default SipHash differ. The verdict is about
this lookup on this host, not about languages.

### Dependency chains: one accumulator versus two

```sh
g++ -O3 -I . -c -o sum_v1.o sum_v1.cpp
g++ -O3 -I . -c -o sum_v2.o sum_v2.cpp

perf benchmark sum_v1.o:work -n v1 -m throughput -e cycles,instructions \
  --data.arg0=1000 --json > sum_v1.json
perf benchmark sum_v2.o:work -n v2 -m throughput -e cycles,instructions \
  --data.arg0=1000 --json > sum_v2.json
perf compare --baseline v1 -e cycles/operations,instructions/operations -- \
  sum_v1.json sum_v2.json
```

| baseline    | challenger  | mode       | event                   | data.rdi | ci_low  | ci_high | p_value  | alpha | diff    |
| :---------- | :---------- | :--------- | :---------------------- | :------- | :------ | :------ | :------- | :---- | :------ |
| v1-a53a8a38 | v2-6292af56 | throughput | cycles/operations       | 1000     | -48.47% | -48.46% | 0.00e+00 | 0.05  | -48.46% |
| v1-a53a8a38 | v2-6292af56 | throughput | instructions/operations | 1000     | -29.76% | -29.76% | 0.00e+00 | 0.05  | -29.76% |

The [Optimization](#optimization-binary-passes-and-source-changes) section
checks the mechanism with top-down counters and `perf analyze`;
[Top-down microarchitecture analysis](#top-down-microarchitecture-analysis)
explains why `be-bound` falls and `retiring` rises when the chain breaks.

### Python API and comparison options

```py
import pandas as pd

cpp = perf.benchmark(
    "fizz_cpp.o:fizz_buzz",
    name="cpp",
    mode=["throughput"],
    event=["cycles", "instructions"],
    data={"rdi": [1, 3, 5, 15]},
)
rust = perf.benchmark(
    "fizz_rust.o:fizz_buzz",
    name="rust",
    mode=["throughput"],
    event=["cycles", "instructions"],
    data={"rdi": [1, 3, 5, 15]},
)
verdict = perf.compare(pd.concat([cpp, rust]), baseline="cpp")
print(verdict[["baseline", "challenger", "event", "p_value", "significant", "diff"]])
```

```sh
perf compare -e cycles/operations --baseline cpp --alpha 0.01 -- cmp_cpp.json cmp_rust.json
perf compare -e cycles/operations -f 'mode == "throughput"' -- cmp_cpp.json cmp_rust.json
perf compare -e '@ipc,@branch-miss-rate,@cache-miss-rate' --sort-by=diff -- cmp_cpp.json cmp_rust.json
perf compare -e cycles/operations,instructions/operations \
  -g mode,@config,data.* -- cmp_cpp.json cmp_rust.json
perf compare -e cycles/operations,instructions/operations --baseline cpp \
  --json > verdict.json -- cmp_cpp.json cmp_rust.json
perf view -- verdict.json
```

| Field         | Meaning                                                        |
| ------------- | -------------------------------------------------------------- |
| `baseline`    | variant used as H0 reference                                   |
| `challenger`  | variant tested against it                                      |
| `ci_low/high` | BCa bootstrap interval of the percentage difference            |
| `p_value`     | raw combined p-value (`max` of Welch and permutation p-values) |
| `p_adjusted`  | p-value after Holm/BH multiple-comparison correction           |
| `alpha`       | decision threshold (default from `src/perf/cfg.ini`)             |
| `significant` | `p_adjusted < alpha`                                           |
| `n_a/n_b`     | usable samples on each side                                    |
| `n_required`  | per-side samples for 80% power against the observed effect     |
| `diff`        | signed percentage when significant, `-` otherwise              |

> [!IMPORTANT]
> Two tables side by side are not a result. A significant delta plus a
> mechanism (top-down slot, counter, instruction property) is a result; a
> delta alone is a coincidence candidate. If `p_value`/`p_adjusted` is null or
> there are fewer than two usable samples per side, the verdict is inconclusive,
> not “no difference”. When `n_a`/`n_b` are below `n_required`, collect more
> samples before calling a non-significant result final.

See [`perf compare`](bin/README.md#perf-compare).

## Optimization: binary passes and source changes

### Binary-level optimizations

`perf optimize` rewrites an ELF from measured hotness. Data is required:
benchmark/profile/analyze JSON, a directory of them, a pandas table, or
`perf.data`. Output defaults to `EXEC.opt<EXT>` (`work` → `work.opt`).
Runnable examples: [`alignment.c`](examples/x86_64/alignment.c) (layout/align pass plus
equivalence proof) and [`layout.rs`](examples/x86_64/layout.rs) (function alignment/order
and `--icache` sweeps).

```sh
perf benchmark work.o:work -n work -m throughput -e cycles,instructions \
  --data.arg0=1000 --json > work.json
perf benchmark peep:peep -n peep -m throughput -e cycles,instructions \
  --data.arg0=41 --json > peep.json

perf optimize work --list -- work.json
```

```text
name                                     address      size hotness
main                                     0x1040      48 0.000
_start                                   0x1070      38 0.000
...
work                                     0x1160      36 1.000
```

```sh
perf optimize work --dry-run -- work.json
```

```text
opt: peephole, branch, layout, align
main 0x1040->0x1040 size 48 kept hotness 0.000
...
work 0x1160->0x1160 size 36 kept hotness 1.000
```

```sh
perf optimize work -o work.opt -- work.json
```

| name | address | new_address | size | hotness | moved |
| :--- | :------ | :---------- | :--- | :------ | :---- |
| main | 0x1040  | 0x1040      | 48   | 0.000   |       |
| ...  |         |             |      |         |       |
| work | 0x1160  | 0x1160      | 36   | 1.000   |       |

```text
layout: skipped (aligned layout does not fit .text; keeping the original order (safe fallback))
wrote work.opt
```

Passes:

| Pass       | Rewrites                                                                    | Layout             |
| ---------- | --------------------------------------------------------------------------- | ------------------ |
| `peephole` | no-op `mov`/`xchg`/`lea`, shift by 0, `movabs` shrinking, NOP normalization | same function size |
| `branch`   | jump-to-jump chains, jumps to next instruction, conditional inversion       | same function size |
| `layout`   | whole functions hot-first, every reference fixed                            | permutes functions |
| `align`    | extra hot-function alignment; implies layout                                | permutes functions |

Safe fallbacks are normal: non-PIE skips layout; indirect jumps, absolute
`.text` addresses, text relocations, or exception tables keep the original
layout; an aligned layout that does not fit keeps the original order. The
report says why.

Targeted runs:

```sh
perf optimize work -o work.align --opt layout,align \
  --config.layout.align=64 --config.layout.order=hot-first -- work.json
perf optimize work -o work.peep --opt peephole,branch -- work.json
```

```sh
perf optimize peep -o peep.opt --opt peephole --json > peep_opt.json -- peep.json
jq '{opt, peephole}' peep_opt.json
```

```json
{
  "opt": ["peephole"],
  "peephole": {
    "mov_self": 0,
    "movabs": 0,
    "nop_norm": 0,
    "lea_self": 1,
    "xchg_self": 0,
    "shift_zero": 0,
    "push_pop": 0
  }
}
```

One `lea rax, [rax]` became a NOP. The instruction count per operation is still
5; the pass is correct, but this is not a speedup. Measure before claiming one:

```sh
perf benchmark work.opt:work -n work-opt -m throughput -e cycles,instructions \
  --data.arg0=1000 --json > work_opt.json
perf compare --baseline work -e cycles/operations -- work.json work_opt.json
perf view -e 'cycles/operations' -g 'file,name' --stat min,median -- work.json work_opt.json
```

```py
report = perf.optimize(
    exec="work",
    output="work.opt",
    data=["work.json"],
    opt=["peephole", "branch", "layout", "align"],
)
print(report[["name", "size", "new_size", "hotness", "moved"]])
print(report.attrs["layout_skipped"])
```

Each peephole/branch rewrite is proven equivalent before it is kept. The
prover symbolically explores both versions from the same inputs and compares
registers, flags, vectors, and memory:

```py
from perf.arch import arch as get_arch
from perf.mca import prove

arch = get_arch()
before = arch.assemble("mov rax, rax", 0x400000)
after = bytes(arch.optimal_nops(len(before)))

proven = prove(before, after, base=0x400000)
print(proven.status, proven.reason)  # proven all explored paths are equivalent
assert proven  # the `mov_self` rewrite is kept

bad_before = arch.assemble("mov eax, 1", 0x400000)
bad_after = arch.assemble("mov eax, 2", 0x400000)
disproven = prove(bad_before, bad_after, base=0x400000)
print(disproven.status, disproven.detail)  # counterexample rax
print(disproven.counterexample)  # {'reg': {...}} shows the differing input
assert not disproven  # such a rewrite is reverted
```

`perf.optimize` records the outcome per function in `report.attrs["proof"]`
(`checked`/`proven`/`failed`/`skipped`); a failed proof restores the original
bytes.

### Source optimization with a verified mechanism

Baseline: `sum_v1` keeps one accumulator, so `s = s * 3 + i` is a 3-cycle
dependency chain. Candidate: `sum_v2` uses two independent accumulators.
[`inline.c`](examples/x86_64/inline.c) is a runnable source change comparing a
`noinline` helper with an always-inline one.

Measure first:

```sh
perf benchmark sum_v1.o:work -n v1 -m throughput -e cycles,instructions \
  --data.arg0=1000 --json > sum_v1.json
perf benchmark sum_v2.o:work -n v2 -m throughput -e cycles,instructions \
  --data.arg0=1000 --json > sum_v2.json
perf compare --baseline v1 -e cycles/operations,instructions/operations -- \
  sum_v1.json sum_v2.json
```

| baseline    | challenger  | mode       | event                   | data.rdi | ci_low  | ci_high | p_value  | alpha | diff    |
| :---------- | :---------- | :--------- | :---------------------- | :------- | :------ | :------ | :------- | :---- | :------ |
| v1-a53a8a38 | v2-6292af56 | throughput | cycles/operations       | 1000     | -48.47% | -48.46% | 0.00e+00 | 0.05  | -48.46% |
| v1-a53a8a38 | v2-6292af56 | throughput | instructions/operations | 1000     | -29.76% | -29.76% | 0.00e+00 | 0.05  | -29.76% |

Mechanism check with top-down (see
[Top-down microarchitecture analysis](#top-down-microarchitecture-analysis) for
the full method):

```sh
for v in v1 v2; do
  perf benchmark sum_$v.o:work -n $v -m throughput -e 'topdown-*' \
    --data.arg0=1000 |
    perf view -e 'topdown-retiring,topdown-bad-spec,topdown-fe-bound,topdown-be-bound' \
      -g 'file,name,mode' --stat median
done
```

| file              | name | mode       | stat   | topdown-retiring | topdown-bad-spec | topdown-fe-bound | topdown-be-bound |
| :---------------- | :--- | :--------- | :----- | :--------------- | :--------------- | :--------------- | :--------------- |
| sum_v1.o@373c2d0b | v1   | throughput | median | 23.10            | 0.39             | 0.98             | 75.04            |
| sum_v2.o@2d5a4d00 | v2   | throughput | median | 33.63            | 0.78             | 1.56             | 63.38            |

The candidate moves work from `be-bound` to `retiring`, consistent with breaking
the dependency chain. The static model agrees:

```sh
perf analyze sum_v2.o:work -e index,assembly-intel,latency,throughput --data.arg0=1000
```

| index | assembly-intel           | latency | throughput |
| :---- | :----------------------- | :------ | :--------- |
| ...   |                          |         |            |
| 11    | lea eax, [rax + rax*2]   | 1.00    | 0.20       |
| 12    | lea ecx, [rcx + rcx*2]   | 1.00    | 0.20       |
| 13    | add eax, edx             | 1.00    | 0.20       |
| 14    | lea ecx, [rdx + rcx + 1] | 1.00    | 0.20       |
| 15    | add edx, 2               | 1.00    | 0.20       |
| ...   |                          |         |            |

Two `lea` chains now run in parallel. The verdict is `accept`: significant,
predicted direction, mechanism confirmed, same host and config.

```py
import pandas as pd

v1 = perf.benchmark(
    "sum_v1.o:work",
    name="v1",
    mode=["throughput"],
    event=["cycles", "instructions"],
    data={"rdi": 1000},
)
v2 = perf.benchmark(
    "sum_v2.o:work",
    name="v2",
    mode=["throughput"],
    event=["cycles", "instructions"],
    data={"rdi": 1000},
)
print(perf.compare(pd.concat([v1, v2]), baseline="v1"))
```

Visualize the win as an ECDF and as a bar chart (see
[Visualization](#visualization) for chart types):

```sh
perf plot --config.backend=ascii --config.figure.figsize='[6,4]' \
  -e 'cycles/operations' -t ecdf -- sum_v1.json sum_v2.json
perf plot --config.backend=ascii --config.figure.figsize='[6,4]' \
  -e 'cycles/operations' -t bar -- sum_v1.json sum_v2.json
```

For source-level optimization guidance, see [Software Optimization
Resources](https://www.agner.org/optimize).

See [perf optimize](bin/README.md#perf-optimize).

## Visualization

### Aggregated tables

`perf view` aggregates; it is often enough. [`memory.c`](examples/x86_64/memory.c) runs
the same table and bar chart workflow over a cache-tier sweep.

```sh
perf view -g 'data.rdi' -e 'cycles/operations,instructions/operations' \
  --stat min,median,p90,p99,max -- fizz_cpp.json
```

| data.rdi      | stat   | cycles/operations | instructions/operations |
| :------------ | :----- | :---------------- | :---------------------- |
| [1, 3, 5, 15] | min    | 2.00              | 11.41                   |
| [1, 3, 5, 15] | median | 2.97              | 11.63                   |
| [1, 3, 5, 15] | p90    | 3.96              | 11.68                   |
| [1, 3, 5, 15] | p99    | 4.08              | 11.76                   |
| [1, 3, 5, 15] | max    | 4.25              | 11.83                   |

Use `-g '' -s ''` for raw rows, `-g 'file,name,mode'` to drop the config and
data keys from grouping, and `-f 'mode == "latency"'` to filter. Group by any
config axis to read a sweep:

```sh
perf view -e 'cycles/operations' -g 'config.dcache' --stat min,median,p90 -- cache.json
perf view -e 'cycles/operations' -g 'file,name' --stat min,median -- sum_v1.json sum_v2.json
perf view -e 'cycles/operations' -g 'file,name,mode,data.rdi' --stat min,median -- fizz_c.json fizz_cpp.json
perf view -e 'cycles/operations,instructions/operations,@ipc' -g 'name,mode' \
  --stat min,median,p99 --sort-by=-cycles/operations -- bench.json
```

Metric aliases (`@ipc`, `@branch-miss-rate`, `@cache-miss-rate`, ...) expand inside
`-e` expressions, compose with each other, and work with pandas methods such as
`clip` and `round`. `--sort-by` sorts the final table by comma-separated columns;
prefix a column with `-` (or suffix `:desc`) for descending. `perf view -i` opens
an IPython session with the row frame as `df`:

```sh
perf view -e '@ipc/operations,@branch-miss-rate,@cache-miss-rate' \
  -g 'name,mode' --stat min,median,p90,p99 -- bench.json
perf view -e '@ipc.clip(0, 1),@cpi.round(2)' --stat min,median -- bench.json
perf view -i -e '@ipc,@branch-miss-rate,@cycles-per-operation' -- bench.json
```

```py
df.assign(ipc=df["instructions"] / df["cycles"]).groupby("name")["ipc"].median()
df.groupby(["name", "mode"])["cycles"].quantile([0.5, 0.9, 0.99])
df.query("config.branch == 'unpredictable'").groupby("name")["branch-misses"].median()
```

### Terminal charts: ECDF and bar

`--config.backend=ascii` renders a terminal chart. Size matters: ASCII uses the
terminal window (`COLUMNS`/`LINES`) plus `figure.figsize`; use a small figure
for a compact chart.

ECDF of per-operation cost (dotted vertical lines mark each group's min, median, and max with their values at the top):

```sh
COLUMNS=80 LINES=25 perf plot --config.backend=ascii \
  --config.figure.figsize='[5,3]' -e 'cycles/operations' \
  -t ecdf -- fizz_cpp.json
```

```text

    1.0 ┌                                          !!!!!
  P     │                                        !!!
  r     │                                      !!!
  o 0.8 │                                     !!
  p     │                                     !
  o 0.6 │                                    !!
  r     │       !!!!!!!!!!!!!!!!!!!!!!!!!!!!!!
  t 0.4 │       !
  i     │      !!
  o     │     !!
  n 0.2 │    !!
        │  !!!
    0.0 !!!!─────────────────────────────────────────────┘

         2.0       2.5       3.0       3.5       4.0
                         cycles/operations

 ! fizz_cpp.o@31e39c2a/cpp-0c86c06f/throughput/[1, 3, 5, 15]
```

Categorical bar chart of the cache experiment:

```sh
COLUMNS=80 LINES=25 perf plot --config.backend=ascii \
  --config.figure.figsize='[5,3]' -e cycles -g 'config.dcache' \
  -t bar -- cache.json
```

```text

    300 ┌
        │          cold
    250 │  ┌───────── ────────┐
        │  │                  │
  c     │  │                  │
  y 200 │  │                  │
  c     │  │                  │
  l 150 │  │                  │
  e     │  │                  │
  s 100 │  │                  │
        │  │                  │
     50 │  │                  │             hot
        │  │                  │    ┌───────── ────────┐
      0 └────────────────────────────────────────────────┘
```

The hot bar is below the visible scale because the cold cost is ~250 cycles and
the hot cost is ~5 cycles. Use a log axis (`--config.logy=true`) or the table when
the dynamic range is this large:

```sh
perf plot --config.backend=ascii --config.figure.figsize='[6,4]' \
  --config.logy=true -e 'cycles/operations' -t bar -g 'config.dcache' -- cache.json
```

Compare two binaries as overlapping ECDFs plus rugs on one chart, and as side
bars on two charts:

```sh
perf plot --config.backend=ascii --config.figure.figsize='[6,4]' \
  -e 'cycles/operations' -t ecdf+rug -- sum_v1.json sum_v2.json
perf plot --config.backend=ascii --config.figure.figsize='[6,4]' \
  -e 'cycles/operations' -t bar,ecdf -- sum_v1.json sum_v2.json
```

Distribution and categorical views of the language shootout:

```sh
perf plot --config.backend=ascii --config.figure.figsize='[6,4]' \
  -e 'cycles/operations' -t violin -- cmp_c.json cmp_cpp.json cmp_rust.json
perf plot --config.backend=ascii --config.figure.figsize='[6,4]' \
  -e 'cycles/operations' -t box -- cmp_c.json cmp_cpp.json cmp_rust.json
perf plot --config.backend=ascii --config.figure.figsize='[6,4]' \
  -e 'cycles/operations' -t strip -- cmp_c.json cmp_cpp.json cmp_rust.json
```

Scaling as connected means and as raw dots against the input length:

```sh
perf plot --config.backend=ascii --config.figure.figsize='[6,4]' \
  -e 'cycles/operations' -t point -x data.rsi -- sort_scale.json
perf plot --config.backend=ascii --config.figure.figsize='[6,4]' \
  -e 'cycles/operations' -t scatter -x data.rsi -- sort_scale.json
perf plot --config.backend=ascii --config.figure.figsize='[6,4]' \
  -e 'cycles/operations' -t line -x data.rsi -- sort_scale.json
```

### Control-flow graphs

The same ASCII backend draws the control-flow chart in terminal cells from
analyze rows containing `address`, `size`, and `assembly-intel` or
`assembly-att`:

```sh
perf analyze fizz_cpp.o:fizz_buzz -e address,size,assembly-intel \
  --data.arg0=15 |
  perf plot --config.backend=ascii --config.figure.figsize='[10,6]' -t cfg
```

For machine-readable edges, save the analyze rows and request JSON output:

```sh
perf analyze fizz_cpp.o:fizz_buzz -e address,size,assembly-intel \
  --data.arg0=15 --json > analyze.json
perf plot -t cfg --json > cfg.json -- analyze.json
```

### Chart types and backends

| Type      | Use                                                        |
| --------- | ---------------------------------------------------------- |
| `auto`    | pick `cfg` for analyze rows, `line` with `-x`, else `ecdf` |
| `ecdf`    | distribution of per-operation samples                      |
| `hist`    | step histogram                                             |
| `kde`     | smooth density                                             |
| `rug`     | one tick per sample; overlay with a density chart          |
| `box`     | box-and-whisker per group                                  |
| `boxen`   | letter-value summary for larger samples                    |
| `violin`  | mirrored kernel density per group                          |
| `strip`   | jittered sample dots per group                             |
| `swarm`   | non-overlapping sample dots per group                      |
| `bar`     | mean bar with standard-deviation error bars                |
| `point`   | connected means with error bars                            |
| `scatter` | metric vs `-x` (default `time`)                            |
| `line`    | mean line vs `-x`                                          |
| `cfg`     | control-flow graph from analyze rows                       |

`+` overlays types on the same axes (`-t ecdf+hist`), `,` puts separate axes
side-by-side in the same row (`-t ecdf,hist`), and a repeated `-t` starts a new
row (`-t ecdf+hist+line -t bar`).

```sh
perf plot -t ecdf -t bar --event cycles --event instructions -- bench.json
perf analyze a.out:func | perf plot -t cfg
perf plot --config.backend=ascii -t auto -- bench.json
perf plot --json > plot.json -e cycles/operations -- bench.json
```

| Backend  | Behavior                                                                                      |
| -------- | --------------------------------------------------------------------------------------------- |
| `ascii`  | terminal characters; depends on terminal size and `figure.figsize`                            |
| `sixel`  | pixel chart in a sixel terminal; needs ImageMagick and sixel support                          |
| `window` | interactive GUI (`qtagg`, `tkagg`, GTK, Wx, macOS); blocks until closed                       |
| `agg`    | headless file output (PNG/PDF/SVG) via Python `output=`                                       |
| `auto`   | sixel if available, else ascii, else agg; chart type `-t auto` picks `ecdf`, `cfg`, or `line` |

```sh
perf plot --config.backend=window --config.figure.figsize='[12,6]' -- bench.json
perf plot --config.backend=ascii --config.figure.figsize='[6,4]' -- bench.json
```

Plot defaults live in the `[plot]` section of `src/perf/cfg.ini`; override only
the keys you need in a local `.perfconfig`, for example:

```ini
[plot]
backend = ascii
figure.figsize = [6, 4]
```

For a terminal chart, set `figure.figsize` to a compact size such as `[5, 3]`
or `[6, 4]`; see `src/perf/cfg.ini` for the shipped figure and style defaults.
`window` on a large figure can exceed a laptop screen; shrink it or use sixel.
See [perf plot](bin/README.md#perf-plot).

### Python API and notebooks

```py
import perf

df = perf.benchmark(
    "fizz_cpp.o:fizz_buzz",
    mode=["throughput"],
    event=["cycles", "instructions"],
    data={"rdi": [1, 3, 5, 15]},
)
perf.plot(df, type=["ecdf"], event=["cycles"])

df["cycles/operations"] = df["cycles"] / df["operations"]
perf.plot(
    df,
    type=["bar"],
    event=["cycles/operations"],
    config={"backend": "ascii", "figure.figsize": [5, 3]},
)
perf.plot(
    df,
    type=["ecdf"],
    event=["cycles"],
    output="fizz-ecdf.png",
    config={"backend": "agg"},
)
```

Both the CLI and the Python API evaluate expression-like `-e`/`event` values
such as `cycles/operations`, so there is no need to create the column first.
Overlay and multi-panel from Python:

```py
perf.plot(df, type=["ecdf+rug"], event=["cycles"])
perf.plot(df, type=["ecdf", "bar"], event=["cycles/operations"])
perf.plot(df, type=["point"], event=["cycles/operations"], xaxis="data.rdi")
```

Start Jupyter from the repository root:

```sh
jupyter lab studies/
```

Run one notebook without opening a browser:

```sh
papermill studies/x86_64/bad_speculation/cond.ipynb /tmp/cond.out.ipynb
```

A notebook cell follows the same API:

```py
import perf

perf.system.info()
df = perf.benchmark(
    target={"asm": "mov rax, [rdi]"},
    mode=["latency"],
    event=["cycles"],
    config={"dcache": ["hot", "cold"]},
)
df.groupby("config.dcache")["cycles"].median()
perf.plot(df, type=["ecdf"], event="cycles", groupby="config.dcache")
```

Studied notebooks (re-measure on your host; the checked-in outputs are not
portable numbers):

| Slot            | Notebook                                                              | Shows                                 |
| --------------- | --------------------------------------------------------------------- | ------------------------------------- |
| Retiring        | [retiring/ipc](studies/x86_64/retiring/ipc.ipynb)                     | IPC and dispatch width                |
| Bad speculation | [bad_speculation/cond](studies/x86_64/bad_speculation/cond.ipynb)     | predictable vs unpredictable branches |
| Bad speculation | [bad_speculation/cmov](studies/x86_64/bad_speculation/cmov.ipynb)     | cmov vs branch                        |
| Bad speculation | [bad_speculation/branch](studies/x86_64/bad_speculation/branch.ipynb) | if/else layout                        |
| Frontend bound  | [frontend_bound/icache](studies/x86_64/frontend_bound/icache.ipynb)   | alignment and instruction footprint   |
| Backend bound   | [backend_bound/dcache](studies/x86_64/backend_bound/dcache.ipynb)     | cache tiers and load latency          |
| Backend bound   | [backend_bound/dsize](studies/x86_64/backend_bound/dsize.ipynb)       | `qsort` input-size scaling            |

See [Studies](studies/README.md) for the run commands.

## Top-down microarchitecture analysis

Top-down names the dominant bottleneck before any line edit. Measure the four
level-1 slots on the unchanged baseline and candidate, name the slot that
moves, then confirm it with raw counters and `perf analyze`.
[`topdown.rs`](examples/x86_64/topdown.rs) measures all four level-1 slots on Rust
functions, and [`branch.cpp`](examples/x86_64/branch.cpp) drives the branch workflow
below. Never guess a
bound the PMU does not export; if `topdown-*` is unknown on this host, use raw
counters and say so. See [skills/perf/perf-benchmark/SKILL.md](skills/perf/perf-benchmark/SKILL.md)
and [skills/perf/perf-stat/SKILL.md](skills/perf/perf-stat/SKILL.md) for the full attribution and
falsification workflow. The method and its slot
definitions are documented in the
[Top-down Microarchitecture Analysis](https://github.com/andikleen/pmu-tools/wiki/toplev-manual)
manual.

Measure all four slots together on a pinned config:

```sh
PIN=(
  --config.backend=loop --config.backend.loop.runs=10
  --config.branch=predictable --config.dcache=hot --config.dtlb=hot
  --config.icache=hot --config.itlb=hot
  --config.func.align=16 --config.func.order=original
  --config.thread.affinity=0
)

perf benchmark sum_v1.o:work -m throughput -e 'topdown-*' \
  --data.arg0=1000 "${PIN[@]}" --json > v1-topdown.json
perf benchmark sum_v2.o:work -m throughput -e 'topdown-*' \
  --data.arg0=1000 "${PIN[@]}" --json > v2-topdown.json
perf view -e 'topdown-retiring,topdown-bad-spec,topdown-fe-bound,topdown-be-bound' \
  -g 'file,name,mode' --stat median -- v1-topdown.json v2-topdown.json
```

| file              | name | mode       | stat   | topdown-retiring | topdown-bad-spec | topdown-fe-bound | topdown-be-bound |
| :---------------- | :--- | :--------- | :----- | :--------------- | :--------------- | :--------------- | :--------------- |
| sum_v1.o@373c2d0b | v1   | throughput | median | 23.10            | 0.39             | 0.98             | 75.04            |
| sum_v2.o@2d5a4d00 | v2   | throughput | median | 33.63            | 0.78             | 1.56             | 63.38            |

Read the row as a whole: the four percentages share one slots leader and sum
near 100% when all four are exported. Here `be-bound` dominates `v1`, and `v2`
moves share from `be-bound` to `retiring`. That predicts fewer cycles per
operation with higher IPC, which `perf compare` then checks.

Signals that discriminate the next experiment:

| Signal                                          | Meaning                                     |
| ----------------------------------------------- | ------------------------------------------- |
| IPC far below machine width                     | dependency chain or port pressure           |
| `branch-misses` high per branch                 | unpredictable control flow; bad speculation |
| `L1-dcache-load-misses` >> `LLC-load-misses`    | L1 capacity/conflict, not DRAM              |
| `dcache=cold` >> `dcache=hot`                   | working set does not fit L1                 |
| `dtlb=cold` gap >> `dtlb=hot` gap               | page-walk bound; fewer or huge pages        |
| `topdown-fe-bound` high with a small `itlb` gap | decoder/branch density, not TLB             |
| `topdown-be-bound` high                         | memory/back-end bound                       |
| `topdown-retiring` high with low IPC            | issue width or a dependency chain           |

Dominant slot to experiment mapping. Each row is one controlled workflow;
run the observation, predict the slot that should move, then evaluate with
`perf compare`:

| Dominant slot                           | First observation                              | Experiment                                               | Accept when                                               |
| --------------------------------------- | ---------------------------------------------- | -------------------------------------------------------- | --------------------------------------------------------- |
| `bad-spec`                              | `branch-misses`; predictable vs unpredictable  | `--config.branch=predictable,unpredictable`              | unpredictable is significantly slower and bad-spec rises  |
| `fe-bound` with an icache gap           | `icache=hot` vs `cold`, iTLB, code size        | `--config.icache=hot,cold`                               | cold is significantly slower and fe-bound rises           |
| `fe-bound` with an alignment/layout gap | code alignment, function order, hotness        | one code change (`perf optimize ... --opt layout,align`) | change clears `perf compare` and fe-bound/icache improves |
| `be-bound` with a dcache gap            | L1d misses vs LLC misses                       | `--config.dcache=hot,cold`                               | cold is significantly slower and L1d misses rise          |
| `be-bound` with a dtlb gap              | `dtlb=hot` vs `cold`, dTLB misses              | observation only; test a code change that reduces pages  | change clears `perf compare` and dTLB misses fall         |
| `be-bound` without a cache/TLB gap      | per-instruction latency, IPC                   | `perf analyze`; one code change                          | change clears `perf compare` and IPC/field moves          |
| `retiring` with low IPC                 | latency vs throughput, per-instruction latency | one code change; `perf analyze`                          | change clears `perf compare` and IPC rises                |
| `retiring` near machine width           | no dominant slot                               | stop; do not optimize noise                              | no experiment is justified                                |
| `null` / unsupported                    | raw counters only                              | do not guess a bottleneck                                | only a measured code change is accepted                   |

Three worked workflows beyond the `sum` chain:

Branch workflow. Confirm the predictor is the mechanism before touching code:

```sh
perf benchmark 'branch.s:branchy..branchy_end' -m throughput \
  -e cycles,branch-misses --data.arg0='[0,1]' \
  --config.branch=predictable,unpredictable --json > branch.json
perf view -e 'branch-misses/operations,cycles/operations' \
  -g 'config.branch' --stat min,median -- branch.json
perf benchmark 'branch.s:branchy..branchy_end' -m throughput -e 'topdown-*' \
  --data.arg0='[0,1]' --config.branch=predictable,unpredictable --json > branch-top.json
perf view -e 'topdown-bad-spec,topdown-retiring' \
  -g 'config.branch' --stat median -- branch-top.json
```

Cache workflow. Separate L1 from DRAM with misses, then with top-down:

```sh
perf benchmark 'mov rax, [rdi]' -m latency \
  -e cycles,L1-dcache-load-misses,LLC-load-misses \
  --data.rdi=0x42000000000 '--data[0x42000000000]=123' \
  --config.dcache=hot,cold --json > cache-miss.json
perf view -e 'cycles/operations' -g 'config.dcache' --stat min,median -- cache-miss.json
perf benchmark 'mov rax, [rdi]' -m latency -e 'topdown-*' \
  --data.rdi=0x42000000000 '--data[0x42000000000]=123' \
  --config.dcache=hot,cold --json > cache-top.json
```

Frontend workflow. Alignment is an observation, then a binary change:

```sh
perf benchmark fizz_cpp.o:fizz_buzz -m throughput -e cycles \
  --data.arg0=15 --config.code.align=1,16 --json > align.json
perf view -e 'cycles/operations' -g 'config.code.align' --stat min,median -- align.json
perf optimize work -o work.align --opt layout,align \
  --config.layout.align=64 -- work.json
perf benchmark work.align:work -m throughput -e cycles --data.arg0=1000 --json > work_align.json
perf compare --baseline work -e cycles/operations -- work.json work_align.json
```

The notebooks linked in [Python API and notebooks](#python-api-and-notebooks)
are the reference for method, not a source of numbers. Re-measure on the
current host; do not copy notebook numbers.

## End-to-end workflow

A compact experiment record for the sum change (see
[Runnable x86-64 examples](#runnable-x86-64-examples) for complete kernels):

```sh
# 1. Observe: host and current cost
perf system info --json > env.json
perf system test --json > selftest.json

# 2. Baseline with a pinned config
PIN=(
  --config.backend=loop --config.backend.loop.runs=10
  --config.branch=predictable --config.dcache=hot --config.dtlb=hot
  --config.icache=hot --config.itlb=hot
  --config.func.align=16 --config.func.order=original
  --config.thread.affinity=0
)
perf benchmark sum_v1.o:work -n v1 -m throughput -e cycles,instructions \
  --data.arg0=1000 "${PIN[@]}" --json > v1.json

# 3. Attribute (if needed)
perf analyze sum_v1.o:work -e index,assembly-intel,latency,throughput --data.arg0=1000
perf benchmark sum_v1.o:work -m throughput -e 'topdown-*' \
  --data.arg0=1000 "${PIN[@]}" --json > v1-topdown.json

# 4. Change one thing, predict, measure
perf benchmark sum_v2.o:work -n v2 -m throughput -e cycles,instructions \
  --data.arg0=1000 "${PIN[@]}" --json > v2.json

# 5. Verdict plus charts
perf compare --baseline v1 -e cycles/operations,instructions/operations -- v1.json v2.json
perf plot --config.backend=ascii --config.figure.figsize='[6,4]' \
  -e 'cycles/operations' -t ecdf -- v1.json v2.json
perf plot --config.backend=ascii --config.figure.figsize='[6,4]' \
  -e 'cycles/operations' -t bar -- v1.json v2.json

# 6. Optimize the binary only if data supports it
perf optimize work --list -- work.json
perf optimize work --dry-run -- work.json
```

```py
import pandas as pd

import perf

perf.system.info()
v1 = perf.benchmark(
    "sum_v1.o:work",
    name="v1",
    mode=["throughput"],
    event=["cycles", "instructions"],
    data={"rdi": 1000},
    config={
        "branch": "predictable",
        "dcache": "hot",
        "thread": {"affinity": 0},
    },
)
v2 = perf.benchmark(
    "sum_v2.o:work",
    name="v2",
    mode=["throughput"],
    event=["cycles", "instructions"],
    data={"rdi": 1000},
    config={
        "branch": "predictable",
        "dcache": "hot",
        "thread": {"affinity": 0},
    },
)
print(perf.compare(pd.concat([v1, v2]), baseline="v1"))
perf.plot(pd.concat([v1, v2]), type=["ecdf"], event=["cycles"])
perf.plot(pd.concat([v1, v2]), type=["bar"], event=["cycles/operations"])
```

| Step        | Question                                  | Artifact                       |
| ----------- | ----------------------------------------- | ------------------------------ |
| Observe     | what is the host and current cost?        | `system info`, `benchmark`     |
| Recall      | what did we already measure?              | experiment ledger              |
| Hypothesize | what single mechanism explains the bound? | top-down, counters, `analyze`  |
| Predict     | which metric moves, which direction?      | written record                 |
| Experiment  | what one variable changed?                | one benchmark or one code edit |
| Evaluate    | is the delta real and as predicted?       | `perf compare`                 |
| Remember    | verdict and evidence path                 | append-only ledger             |

Ledger plus reasoning record. Keep one JSONL ledger per project and write the
prediction before the run:

```text
Recall:         <ledger records for this state, or "none for this state">
Observation:    <artifact field> = <value> (<spread>) under <host>
Interpretation: <bound/mechanism> because <topdown/counter/analyze evidence>
Hypothesis:     H-<n>: If <single change>, then <metric> should <direction>
                by <threshold>, while <control metric> stays within <range>
Falsifier:      <observation that would reject the hypothesis>
Experiment:     <one axis or one code change>, <samples>, <exact command>
Evidence:       perf compare: diff=<...>, CI=[<...>, <...>],
                p=<...>, significant=<...>
Mechanism:      <topdown/analyze confirmation or refutation>
Verdict:        accept | reject | inconclusive
Artifacts:      <env.json, old.json, new.json, compare.json, ...>
Memory:         <experiment id / ledger line>
```

Stop rules: stop when the goal is met, hypotheses for the dominant bound are
exhausted, or the counters needed to discriminate the next hypothesis do not
exist. Budget about six experiments per bottleneck. Two consecutive
`inconclusive` results mean the state or measurement is incomplete, not that the
code cannot be optimized. Restore affinity, priority, NUMA binding, and a profile
saved before tuning (`perf system tune --profile=FILE`) if you tuned. Remove
scratch binaries.

`perf benchmark --debug` prints the resolved config, found solutions,
synthesized data, full harness assembly, and per-run results to stderr. Most
commands also accept `-i` for an IPython session with the result frame in `df`
(`benchmark`, `analyze`, `compare`, `view`, `plot`, and `system` do;
`optimize` and `profile` do not); use it for ad-hoc pandas work, or use a
notebook for a repeatable version.

The full state machine, stop rules, and reasoning record are in
[skills/README.md](skills/README.md). For the general methodology behind this
loop, see
[Performance Analysis Methodology](https://www.brendangregg.com/methodology.html).

## References

### Events

| Family   | Examples                                                                       |
| -------- | ------------------------------------------------------------------------------ |
| core     | `cycles`, `instructions`, `branch-instructions`, `branch-misses`               |
| cache    | `L1-dcache-load-misses`, `LLC-load-misses`, `cache-misses`, `cache-references` |
| TLB      | `dTLB-load-misses`, `iTLB-load-misses`                                         |
| top-down | `topdown-*` (retiring, bad-spec, fe-bound, be-bound)                           |
| time     | `duration_time` (ns via `rdtsc`; no PMU)                                       |
| software | `idle-cycles-frontend`, `idle-cycles-backend`                                  |
| memory   | `peak-rss`, `rss`, `@mem` (process memory; benchmark-only, no PMU)             |
| raw      | `rXXXX`, `cpu/...`, `cpu_core/...`, `cpu_atom/...`                             |

Comma-separated events share one measurement; a repeated `-e` is a separate
measurement. Wildcards expand (`-e 'topdown-*'`, `-e 'data*'`). Counting
modifiers `:u`, `:k`, `:h`, `:G`, and `:H`, plus precision `:p`/`:pp`/`:ppp`,
work; other modifiers are rejected. See [Events](bin/README.md#events).

`topdown-*` expands to the four level-1 slots plus the slots leader. If the PMU
does not export them, the command fails with `unknown event`, not zeros. The
four slots are percentages of the slots leader and should be read together.

Process memory events are benchmark-only and need no PMU: `peak-rss` (`VmHWM`),
`rss` (`VmRSS`), `peak-vsize`, `vsize`, `rss-anon`, `rss-file`, `rss-shmem`,
`vm-data`, `vm-stack`, `vm-exe`, `vm-lib`, `vm-pte`, `vm-swap`, `vm-lck`,
`vm-pin`, and `hugepages` (all of them via `@mem`). Values are bytes of growth
over the baseline captured for the measurement; `peak-rss` resets the kernel
high-water mark before every run, so runs do not accumulate earlier peaks.
`perf profile` rejects memory events.

```sh
perf benchmark work.o:work -m latency -e peak-rss,rss --data.arg0=1000
```

```sh
perf benchmark work.o:work -m throughput -e 'topdown-*' --data.arg0=1000 |
  perf view -g 'data.rdi' \
    -e 'topdown-retiring,topdown-bad-spec,topdown-fe-bound,topdown-be-bound' \
    --stat min,median
```

| data.rdi | stat   | topdown-retiring | topdown-bad-spec | topdown-fe-bound | topdown-be-bound |
| :------- | :----- | :--------------- | :--------------- | :--------------- | :--------------- |
| 1000.00  | min    | 23.10            | 0.39             | 0.78             | 75.23            |
| 1000.00  | median | 23.10            | 0.39             | 0.78             | 75.24            |

Separate groups when events cannot share counters:

```sh
perf benchmark work.o:work -m throughput -e cycles,instructions -e 'topdown-*' --data.arg0=1000
```

## Further reading

### References

- [CLI reference](bin/README.md) - Command line reference
- [Python API](src/README.md#api) - Python API synopsis
- [Code markers](lib/README.md) - Optional C/C++/Rust/Zig code markers
- [Examples](examples/README.md) - Self-contained C, C++, Rust, and assembly examples
- [Studies](studies/README.md) - Top-down microarchitecture analysis method
- [Skills](skills/README.md) - Performance engineering with linux-perf and perf-labs/perf
- [How it works](src/README.md#how-it-works) - Symbolic exploration, JIT harness, CPU control, hardware counters

### Specifications

- [Intel Software Developer's Manual](https://www.intel.com/content/www/us/en/developer/articles/technical/intel-sdm.html) - x86 architecture reference
- [AMD Reference Manual](https://docs.amd.com) - AMD architecture reference
- [ARM Architecture Reference Manual](https://developer.arm.com/documentation/ddi0487/latest) - ARM architecture reference
- [Nvidia Reference Manual](https://docs.nvidia.com) - Nvidia architecture reference
- [RISC-V Ratified Specifications](https://docs.riscv.org) - RISC-V ISA specifications
- [ABI, DWARF, ELF](https://refspecs.linuxbase.org) - Binary interface and debugging format specifications
- [Kernel](https://docs.kernel.org) - The Linux Kernel documentation

### Resources

- [Software Optimization Resources](https://www.agner.org/optimize) - Agner Fog's optimization guides
- [Performance Analysis and Tuning on Modern CPUs](https://github.com/dendibakh/perf-book/releases) - Denis Bakhvalov's performance book
- [Algorithms for Modern Hardware](https://en.algorithmica.org/hpc) - Algorithmic performance handbook
- [Performance Engineering of Software Systems](https://ocw.mit.edu/courses/6-172-performance-engineering-of-software-systems-fall-2018/video_galleries/lecture-videos/) - MIT course lectures
- [Computer Architecture](https://www.youtube.com/@OnurMutluLectures) - Onur Mutlu lecture series
- [CPU Performance Engineering](https://github.com/usamahz/cpu-performance-engineering) - CPU performance engineering resources
- [GPU Performance Engineering](https://github.com/wafer-ai/gpu-perf-engineering-resources) - GPU performance engineering resources
