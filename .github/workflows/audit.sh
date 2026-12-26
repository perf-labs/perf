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
args=(--strict --progress-spinner off --format markdown)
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
pip-audit "${args[@]}"
