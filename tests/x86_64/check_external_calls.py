import json
import sys

cases = [
    (sys.argv[index], int(sys.argv[index + 1])) for index in range(1, len(sys.argv), 2)
]
for path, minimum_calls in cases:
    with open(path, encoding="utf-8") as handle:
        rows = json.load(handle)["output"]
    executed_calls = [
        index
        for index, row in enumerate(rows)
        if str(row.get("assembly-intel", "")).startswith("call ") and row.get("data")
    ]
    assert len(executed_calls) >= minimum_calls, (path, executed_calls)
    last_call = executed_calls[-1]
    assert any(row.get("data") for row in rows[last_call + 1 :]), path
print("EXTERNAL_ANALYZE_CASES_OK")
