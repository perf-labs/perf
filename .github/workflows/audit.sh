#!/bin/bash
#
# The MIT License (MIT)
#
# Copyright (c) 2026 Kris Jusiak <kris@jusiak.net>
#
# Permission is hereby granted, free of charge, to any person obtaining a copy
# of this software and associated documentation files (the "Software"), to deal
# in the Software without restriction, including without limitation the rights
# to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
# copies of the Software, and to permit persons to whom the Software is
# furnished to do so, subject to the following conditions:
#
# The above copyright notice and this permission notice shall be included in all
# copies or substantial portions of the Software.
#
# THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
# IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
# FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
# AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
# LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
# OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
# SOFTWARE.

set -euo pipefail

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

python -m venv "$work/venv"
source "$work/venv/bin/activate"
pip install -q '.[test]'
args=(--strict --progress-spinner off --format json --output "$work/audit.json")
while IFS= read -r vuln_id; do
    if [ -n "$vuln_id" ]; then
        args+=(--ignore-vuln "$vuln_id")
    fi
done < <(python - <<'PY'
import tomllib

with open("pyproject.toml", "rb") as file:
    config = tomllib.load(file)

for vuln_id in config.get("tool", {}).get("audit", {}).get("ignore-vulns", []):
    print(vuln_id)
PY
)
status=0
pip-audit "${args[@]}" || status=$?
if [ ! -s "$work/audit.json" ]; then
    if [ "$status" -ne 0 ]; then
        exit "$status"
    fi
    echo "pip-audit produced no audit results" >&2
    exit 1
fi
python - "$work/audit.json" <<'PY'
import json
import sys
import tomllib
from pathlib import Path

with Path("pyproject.toml").open("rb") as file:
    config = tomllib.load(file)
exceptions = config.get("tool", {}).get("audit", {}).get("ignore-vulns", [])
with Path(sys.argv[1]).open(encoding="utf-8") as file:
    report = json.load(file)


def cell(value):
    return " ".join(str(value or "").split()).replace("|", "\\|") or "-"


dependencies = sorted(
    report.get("dependencies", []),
    key=lambda dep: str(dep.get("name", "")).lower(),
)
print("| Package | Version | Vulnerabilities |")
print("|---------|---------|-----------------|")
for dep in dependencies:
    name = cell(dep.get("name"))
    version = cell(dep.get("version"))
    if dep.get("skip_reason"):
        vulnerabilities = cell(f"skipped: {dep['skip_reason']}")
    else:
        ids = list(dict.fromkeys(
            str(vuln["id"]) for vuln in dep.get("vulns", []) if vuln.get("id")
        ))
        vulnerabilities = cell(", ".join(ids) if ids else "none")
    print(f"| {name} | {version} | {vulnerabilities} |")
if exceptions:
    print()
    print("Ignored exceptions from `pyproject.toml`:")
    print()
    for vuln_id in exceptions:
        print(f"- `{cell(vuln_id)}`")
PY
if [ "$status" -ne 0 ]; then
    exit "$status"
fi
