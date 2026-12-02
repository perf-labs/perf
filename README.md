# perf-labs/perf

> tune → (profile → benchmark → analyze → optimize) ↻

## Requirements

- [Python 3.12+](https://www.python.org) (see [pyproject.toml](pyproject.toml))
- [Linux 6.x+](https://kernel.org) (requires [linux-perf](https://perfwiki.github.io/main/))
- [x86-64](https://en.wikipedia.org/wiki/X86) (requires user-space [rdpmc](https://intel.github.io/SDM/instruction/RDPMC.html) access)

## Install

```sh
pip install perf-labs # git+https://github.com/perf-labs/perf.git
```

See [Development](tests/README.md).

## Quick start

```sh
perf system info # --cpu
perf system tune # --dry-run
perf system test # measured vs documented
```

```sh
perf benchmark 'mov rax, [rdi]' | perf plot
perf benchmark /usr/lib/x86_64-linux-gnu/libc.so:strlen | perf view
perf analyze /usr/bin/ls:main
```

```python
import perf
df = perf.benchmark('mov rax, [rdi]', event=["cycles", "instructions"])
(df.instructions / df.cycles).describe()
```

```sh
cat > fizz_buzz.rs <<'RS'
#[no_mangle]
pub extern "C" fn fizz_buzz(n: i32) -> *const std::ffi::c_char {
    match (n % 3, n % 5) {
        (0, 0) => c"FizzBuzz",
        (0, _) => c"Fizz",
        (_, 0) => c"Buzz",
        _ => c"Unknown",
    }.as_ptr()
}
RS
rustc --edition 2021 -O --crate-type=lib --emit=obj fizz_buzz.rs
perf benchmark fizz_buzz.o:fizz_buzz | perf view
perf analyze fizz_buzz.o:fizz_buzz -e source
```

```sh
g++ -O3 fizz_buzz.o - <<'CPP'
extern "C" const char* fizz_buzz(int);
int main() {
    auto hash = 14695981039346656037ull;
    for (auto n = 1; n <= 1000; ++n) {
        for (auto* p = fizz_buzz(n); *p; ++p) {
            hash = (hash ^ static_cast<unsigned char>(*p)) * 1099511628211ull;
        }
    }
    return hash != 0xbc8eb5c315e99906ull;
}
CPP
perf benchmark a.out:main -e cycles,instructions --json v1.json
perf analyze a.out:main -- v1.json
perf profile -f fizz_buzz --json profile.json -- ./a.out
perf optimize a.out -- profile.json
perf benchmark a.out.opt:main -e cycles,instructions --json v2.json
perf compare -- v1.json v2.json
```

See [CLI reference](bin/README.md), [Python API](src/README.md#api), [Code Markers](lib/README.md).

## Further Reading

- [Tutorial](TUTORIAL.md) - End-to-end walkthrough
- [Studies](studies/README.md) - Top-down microarchitecture analysis method
- [Skills](SKILL.md) - The Human–Agent performance engineering loop
- [How it works](src/README.md#how-it-works) - Symbolic exploration, JIT harness, CPU control, hardware counters
- [References](REFERENCES.md) - Vendor manuals, resources

## License

- [MIT](LICENSE)
