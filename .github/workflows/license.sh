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

python -m venv .venv-license
source .venv-license/bin/activate
pip install -e .
pip install pip-licenses

cat > ACKNOWLEDGMENTS.md <<'EOF'
## Acknowledgments

This project incorporates and builds upon open-source software developed by third-party authors and contributors.
Sincere appreciation is extended to the maintainers and contributors of these projects for their work and for making their software available to the open-source community.
The projects, their respective versions, licenses, and upstream repositories are listed below.
All third-party software remains subject to its respective copyright and license terms.

EOF

pip-licenses --format=markdown --with-urls --with-authors --output-file=_ACK_TMP.md
cat _ACK_TMP.md >> ACKNOWLEDGMENTS.md
rm -f _ACK_TMP.md
