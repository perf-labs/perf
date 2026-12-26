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
