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
ruff check src tests bin
ruff format --check src tests bin
deptry src
for proof in proofs/**/*.lean; do lean-runtime check "$proof"; done
find studies -name '*.ipynb' -not -path '*/.ipynb_checkpoints/*' -print0 | xargs -0 -I{} papermill {} /dev/null
.github/workflows/verify.sh # smote tests
```

## References

- [`pytest`](https://docs.pytest.org/en/stable)
- [`ruff`](https://docs.astral.sh/ruff/)
- [`lit`](https://llvm.org/docs/CommandGuide/lit.html)
- [`deptry`](https://deptry.com)
- [`jupyter`](https://jupyter.org)
