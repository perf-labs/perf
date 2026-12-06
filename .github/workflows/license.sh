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
pip install -q .
pip install -q pip-licenses
pip-licenses --format=json --from all --with-urls | python -c 'import json,sys; t=lambda v:next((" ".join(l.split()) for l in str(v or "").splitlines() if l.strip() and set(l.strip()) - set("=-*")), ""); n=lambda p:next((t(p.get(k)) for k in ("License-Expression","License-Metadata","License-Classifier") if t(p.get(k)) not in ("","UNKNOWN") and len(t(p.get(k)))<=100),t(p.get("License-Metadata")) or "UNKNOWN"); c=lambda v:" ".join(str(v or "").split()).replace("|","\\|") or "-"; d=sorted(json.load(sys.stdin),key=lambda p:p["Name"].lower()); print("| Name | Version | License | URL |\n|------|---------|---------|-----|"); [print("| {} | {} | {} | {} |".format(c(p["Name"]),c(p["Version"]),c(n(p))[:100],c(p.get("URL")))) for p in d]'
