import json
import re
import sys
from pathlib import Path

text = Path(sys.argv[1]).read_text(encoding="utf-8", errors="replace")
match = re.search(r"found (\d+) solution\(s\) for target strlen", text)
assert match, "missing exploration summary"
solutions = int(match.group(1))
assert solutions > 0, solutions
marker = "synthesised data (models):\n"
index = text.find(marker)
assert index >= 0, "missing model debug dump"
start = text.index("[", index + len(marker))
models, _end = json.JSONDecoder().raw_decode(text, start)
assert len(models) >= solutions, (len(models), solutions)
addrs = {
    int(addr)
    for model in models
    for addr, _length, _value in (model.get("reads") or ())
}
assert len(addrs) >= 16, len(addrs)
print("STRLEN_ALL_MODELS_OK", solutions, len(models), len(addrs))
