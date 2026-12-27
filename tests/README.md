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

# Tests

## Setup

```sh
git clone https://github.com/perf-labs/perf.git && cd perf
python3 -m venv .venv && . .venv/bin/activate
pip install -e '.[test]' # installs the perf-* commands and test tools
```

## Run

> [!NOTE]
> Coverage must stay at or above 90% (`fail_under` in [pyproject.toml](../pyproject.toml)).
> Use `# pragma: no cover` only for defensive or platform-specific branches.

```
pytest --cov
coverage report
coverage json --fail-under=90
lit -v -j2 --timeout 600 tests/x86_64
lit -v -j2 --timeout 600 examples
ruff check src tests bin
ruff format --check src tests bin
python -m pylint src tests bin/perf-* bin/x86_64/perf-system-test
deptry src
```

## Resources

- [pytest](https://docs.pytest.org/en/stable) - Python testing framework
- [ruff](https://docs.astral.sh/ruff/) - Python linter and formatter
- [pylint](https://pylint.readthedocs.io/) - Python static code analyzer
- [lit](https://llvm.org/docs/CommandGuide/lit.html) - LLVM integrated test runner
- [deptry](https://deptry.com) - Python dependency checker
